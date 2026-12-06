// SVG ladder (1.4 #1) and timeline (1.4 #2). Drawn from rows built by model.mjs; all text via text nodes.
import { h, s, flap } from "./dom.mjs";
import { TICK_BAND, cents, kindWord, ACCENT_KINDS, orderLines, ageText, probToCents, plainReason } from "./model.mjs";
import { utc } from "./dom.mjs";
import { crosshairLayer, wireCrosshair, marksOf } from "./crosshair.mjs";

const INK = "var(--ink)";
const INK2 = "var(--ink2)";
const ACC = "var(--accent)";
const KIND_LETTER = { quote: "Q", reprice: "R", hold: "H", refuse: "X", pull: "P", take: "T", state: "S" };

// --- horizontal ladder (design 4d item 1) ------------------------------------------------------------------
// One price axis in cents. Every mark carries its own short label. Labels sit in lanes above the axis, so none overlap.
const LW = 480, PAD = 30, LANE_H = 20, CHAR_W = 8.2, LD_GAP = 8;

// Pure: place labels left to right. Each takes the first lane where its x range meets no other label (gap included) and stays inside 0..width.
export function layoutLabels(items, { width = LW, charW = CHAR_W, gap = LD_GAP } = {}) {
  const placed = [];
  for (const it of [...items].sort((a, b) => a.x - b.x)) {
    const w = it.text.length * charW + (it.chip ? 10 : 0);
    const left = Math.max(0, Math.min(it.x - w / 2, width - w));
    let lane = 0;
    while (placed.some((p) => p.lane === lane && left < p.boxRight + gap && p.boxLeft < left + w + gap)) lane++;
    placed.push({ ...it, left: left + (it.chip ? 5 : 0), right: left + w - (it.chip ? 5 : 0), lane, boxLeft: left, boxRight: left + w });
  }
  return { placed, lanes: placed.reduce((m, p) => Math.max(m, p.lane + 1), 0) };
}

// Pure: labels as the design draws them. Each label is a box that starts at its mark's x and is joined to the mark by a stem running down. Lane 0 is the
// lowest. A label takes the lowest lane where its box meets no other box, no stem of a label in a higher lane passes through it and its own stem
// meets no box of a lower lane. Boxes stay inside 0..width (a box pushed left still holds its stem). items: [{ id, x, text }].
const STEM_PAD = 3;
export function layoutStems(items, { width = LW, charW = CHAR_W, gap = 6 } = {}) {
  const placed = [];
  for (const it of [...items].sort((a, b) => a.x - b.x)) {
    const w = it.text.length * charW + 2 * STEM_PAD;
    const spots = [Math.max(0, Math.min(it.x - STEM_PAD, width - w)), Math.max(0, Math.min(it.x - w + STEM_PAD, width - w))]; // stem at the left end, else at the right end
    const tries = [];
    for (let lane = 0; lane < 10; lane++) for (const boxLeft of spots) tries.push({ lane, boxLeft, strict: true });
    for (let lane = 0; lane < 40; lane++) tries.push({ lane, boxLeft: spots[0], strict: false }); // never a loop without end: a crowded set takes a stem that crosses a box
    const ok = ({ lane, boxLeft, strict }) => {
      const boxRight = Math.min(width, boxLeft + w);
      if (it.x < boxLeft - 1 || it.x > boxRight + 1) return false;
      return !placed.some((p) => (p.lane === lane ? boxLeft < p.boxRight + gap && p.boxLeft < boxRight + gap : !strict ? false : p.lane > lane ? p.x >= boxLeft - 1 && p.x <= boxRight + 1 : it.x >= p.boxLeft - 1 && it.x <= p.boxRight + 1));
    };
    const pick = tries.find(ok) ?? tries[tries.length - 1];
    placed.push({ ...it, boxLeft: pick.boxLeft, boxRight: Math.min(width, pick.boxLeft + w), left: pick.boxLeft + STEM_PAD, lane: pick.lane });
  }
  return { placed, lanes: placed.reduce((m, p) => Math.max(m, p.lane + 1), 0) };
}

// The axis range: today's auto logic (fair with its band, our orders, other orders, never narrower than 10c); 0 to 100 otherwise.
// Our last cancelled order: shown with its age from the cancel record's own time, hidden after 30 minutes. A past record has no "now", so no age and no hiding.
const CANCEL_MAX_MS = 30 * 60_000;
function cancelledMark(row, nowMs) {
  const c = row.cancelled;
  if (!c || typeof c.price !== "number" || [row.ourBid, row.ourAsk].includes(c.price)) return null;
  if (!row.hasBook) return { ...c, age: null };
  const t = Date.parse(c.t ?? "");
  if (!Number.isFinite(t)) return { ...c, age: null };
  const ms = nowMs - t;
  if (ms > CANCEL_MAX_MS) return null;
  return { ...c, age: ms < 60_000 ? "just now" : `${Math.floor(ms / 60_000)} min ago` };
}

// The axis zooms to the prices in use (design: "YES price 15c to 70c"): the fair price with its give or take, our orders, the cancelled and held prices,
// and the best bid and ask of the live book (the Seed order that opened the market is the best bid or ask). The rest of the Seed book (about 25 orders in a real run) and other traders' orders do not stretch it. Rounded outwards to 5c with one step of room.
export const RANGE_STEP = 5;
export function ladderRange(row, auto, nowMs = Date.now()) {
  if (!auto) return [0, 100];
  const vals = [];
  if (typeof row.fair === "number") vals.push(row.fair + (row.u ?? 0), row.fair - (row.u ?? 0));
  const book = row.hasBook ? [row.venueBid, row.venueAsk] : [];
  for (const v of [row.ourBid, row.ourAsk, cancelledMark(row, nowMs)?.price, ...(row.held ?? []).map((x) => x.price), ...book]) if (typeof v === "number") vals.push(v);
  if (!vals.length) return [0, 100];
  let lo = Math.max(0, Math.floor((Math.min(...vals) - RANGE_STEP) / RANGE_STEP) * RANGE_STEP);
  let hi = Math.min(100, Math.ceil((Math.max(...vals) + RANGE_STEP) / RANGE_STEP) * RANGE_STEP);
  if (hi - lo < 10) { hi = Math.min(100, lo + 10); lo = Math.max(0, hi - 10); }
  return [lo, hi];
}

// The side of another trader's order. /status foreign gives no side; the books levels do (bids and asks by YES cents), else the live
// best bid and ask decide. A price no source can place gets "order".
const r2 = (x) => Math.round(x * 100) / 100;
const sideOf = (price, row) => {
  const inBids = (row.books?.bids ?? []).some(([c]) => r2(c) === r2(price));
  const inAsks = (row.books?.asks ?? []).some(([c]) => r2(c) === r2(price));
  if (inBids !== inAsks) return inBids ? "bid" : "ask";
  if (typeof row.venueBid === "number" && price <= row.venueBid) return "bid";
  if (typeof row.venueAsk === "number" && price >= row.venueAsk) return "ask";
  return "order";
};
const usdText = (x) => `${+Number(x).toFixed(2)}`;

// Other traders' orders as marks: one per side and price, USD summed (the same R129 exposure /status books carry). The Seed is its own
// mark and never joins a sum. At most `cap` marks, the nearest to the fair price; the rest count as "+N more".
export const OTHER_CAP = 8;
// The live Seed orders of this market: [{ side, price }] from the newest /status foreign entries flagged seed (side from the books, as for the dots).
// The depth bars ring a level only when its price AND side match one of these.
export function seedLevelsOf(row) {
  const seen = new Set(), out = [];
  for (const o of row?.foreign ?? []) {
    if (!o.seed || typeof o.price !== "number") continue;
    const side = sideOf(o.price, row), key = `${side}|${o.price}`;
    if ((side === "bid" || side === "ask") && !seen.has(key)) { seen.add(key); out.push({ side, price: o.price }); }
  }
  return out;
}
export function otherMarks(row, cap = OTHER_CAP) {
  const groups = new Map();
  for (const o of row.foreign ?? []) {
    if (typeof o.price !== "number") continue;
    const side = sideOf(o.price, row), key = `${side}|${o.price}|${o.seed ? "seed" : "other"}`;
    const g = groups.get(key) ?? { side, price: o.price, n: 0, usd: 0, seed: Boolean(o.seed) };
    g.n += 1;
    g.usd += typeof o.usd === "number" ? o.usd : 0;
    groups.set(key, g);
  }
  const ref = typeof row.fair === "number" ? row.fair : typeof row.venueBid === "number" && typeof row.venueAsk === "number" ? (row.venueBid + row.venueAsk) / 2 : 50;
  const all = [...groups.values()].map((g) => ({ ...g, usd: r2(g.usd), dist: Math.abs(g.price - ref) })).sort((a, b) => a.dist - b.dist || a.price - b.price);
  // The Seed is never hidden and never in a sum: its marks come first, the others fill the rest of the cap, nearest the fair price.
  // The best bid and best ask groups (the ones the ladder labels) are never hidden either.
  const isBest = (g) => (g.side === "bid" && g.price === row.venueBid) || (g.side === "ask" && g.price === row.venueAsk);
  const seeds = all.filter((g) => g.seed), best = all.filter((g) => !g.seed && isBest(g)), others = all.filter((g) => !g.seed && !isBest(g));
  const room = Math.max(0, cap - seeds.length - best.length);
  const shown = [...seeds, ...best, ...others.slice(0, room)].sort((a, b) => a.dist - b.dist || a.price - b.price);
  const hidden = others.slice(room);
  return { shown, hiddenN: hidden.reduce((a, g) => a + g.n, 0), hiddenUsd: r2(hidden.reduce((a, g) => a + g.usd, 0)), hiddenDist: hidden.map((g) => g.dist) };
}
const sideWord = (side, n) => (side === "order" ? (n === 1 ? "order" : "orders") : n === 1 ? side : `${side}s`);
// "best bid 64c (Seed)" / "best ask 66c \u00b7 USD 8.4": the one label an order of another trader gets.
const bestText = (g) => `best ${g.side} ${cents(g.price)}${g.seed ? " (Seed)" : ` \u00b7 USD ${usdText(g.usd)}`}`;
const groupText = (g) => (g.seed
  ? `${g.n > 1 ? `${g.n} Seed ${sideWord(g.side, g.n)}` : `Seed ${g.side}`} ${cents(g.price)}${g.n > 1 ? ` · USD ${usdText(g.usd)}` : ""}`
  : `${g.n} ${sideWord(g.side, g.n)} ${cents(g.price)} · USD ${usdText(g.usd)}`);

// What the ladder draws, from the row alone: { marks, labels, x }. Mark kinds: band, fair, ours, held, cancelled, ring. `short` words a held label without its
// reason (the narrow drawing has no room; the reason is in the note under it).
function ladderMarks(row, [lo, hi], W = LW, nowMs = Date.now(), short = false) {
  const x = (c) => PAD + ((Math.max(lo, Math.min(hi, c)) - lo) / (hi - lo)) * (W - 2 * PAD);
  const marks = [], labels = [];
  const add = (kind, price, text, extra = {}) => { marks.push({ kind, x: x(price), ...extra }); if (text) labels.push({ id: labels.length, x: x(price), text, cls: kind }); };
  if (typeof row.fair === "number") {
    const u = row.u ?? 0;
    if (u) marks.push({ kind: "band", x: x(row.fair - u), x2: x(row.fair + u) });
    add("fair", row.fair, `fair price ${cents(row.fair)}${u ? `, give or take ${cents(u)}` : ""}`);
  }
  if (typeof row.ourBid === "number") add("ours", row.ourBid, `our bid ${cents(row.ourBid)}`);
  if (typeof row.ourAsk === "number") add("ours", row.ourAsk, `our ask ${cents(row.ourAsk)}`);
  for (const hd of row.held ?? []) {
    if (typeof hd.price !== "number") continue;
    const why = plainReason({ code: hd.code });
    add("held", hd.price, why ? `${hd.side ?? "order"} held${short ? "" : `: ${why}`}` : `${hd.side ?? "order"} ${cents(hd.price)} held`);
  }
  const cm = cancelledMark(row, nowMs);
  if (cm) add("cancelled", cm.price, `${cm.side} ${cents(cm.price)} cancelled${cm.age ? ` ${cm.age}` : ""}`);
  // Only the best bid and the best ask carry a label ("Seed bid 64c" when it is the Seed's); every other Seed order is a quiet ring and every other trader a dot, with the sum in the hover.
  const shown = otherMarks(row).shown.filter((g) => g.price >= lo && g.price <= hi); // an order outside the axis is counted in the note, not drawn on the edge
  const labelled = new Set();
  for (const side of ["bid", "ask"]) {
    const bestPrice = side === "bid" ? row.venueBid : row.venueAsk;
    const at = shown.filter((g) => g.side === side && g.price === bestPrice);
    const pick = at.find((g) => g.seed) ?? at[0];
    if (pick) labelled.add(pick);
  }
  for (const g of shown) add("ring", g.price, labelled.has(g) ? (g.seed ? groupText(g) : `best ${g.side} ${cents(g.price)}`) : null, { seed: g.seed, usd: g.usd, side: g.side, n: g.n, price: g.price });
  return { marks, labels, x };
}

// Other traders: bid ring on the lower row, ask diamond on the upper row, side unknown square; shape carries the side, colour does not.
// The Seed is a thick purple ring (or diamond, square) centred ON the axis, so it never sits under another trader's mark at the same price.
const SEED_R = 7;
function otherShape(m, axisY) {
  const cls = `ld-ring${m.seed ? " seed" : ""}`;
  const tip = s("title", {}, `${m.seed ? "Seed order (Prism\u2019s own)" : "other traders"}: ${m.n} ${sideWord(m.side, m.n)} at ${cents(m.price)}, USD ${usdText(m.usd)}`);
  const cy = m.seed ? axisY : m.side === "ask" ? axisY - 30 : axisY - 18, r = m.seed ? SEED_R : 7;
  if (m.side === "ask") return s("polygon", { class: `${cls} ld-diamond`, points: `${m.x},${cy - r} ${m.x + r},${cy} ${m.x},${cy + r} ${m.x - r},${cy}` }, tip);
  if (m.side === "order") return s("rect", { class: `${cls} ld-square`, x: m.x - (m.seed ? 6 : 5.5), y: m.seed ? axisY - 6 : axisY - 24, width: m.seed ? 12 : 11, height: m.seed ? 12 : 11 }, tip);
  return s("circle", { class: cls, cx: m.x, cy, r }, tip);
}

// The prices outside the venue's band that the axis shows: [[from, to], ...] in cents (below the low edge, above the high edge).
export function ladderZones(lo, hi) {
  const zones = [];
  if (lo < TICK_BAND[0]) zones.push([lo, Math.min(hi, TICK_BAND[0])]);
  if (hi > TICK_BAND[1]) zones.push([Math.max(lo, TICK_BAND[1]), hi]);
  return zones;
}
export const ZONE_TEXT = `Prism accepts orders only from ${TICK_BAND[0]}c to ${TICK_BAND[1]}c`;

const tickStep = (range, most = 7) => [1, 2, 5, 10, 20, 25].find((st) => range / st <= most) ?? 25; // the wide drawing has room for a tick every 5c

// `wide` draws on a 1100-unit axis for a card that spans the page; the text keeps its size, so the marks spread out.
export const LADDER_W = 480, LADDER_W_WIDE = 1100;
export function ladderSvg(row, { auto = false, wide = false, nowMs = Date.now() } = {}) {
  const LW = wide ? LADDER_W_WIDE : LADDER_W;
  const [lo, hi] = ladderRange(row, auto, nowMs);
  const { marks, labels, x } = ladderMarks(row, [lo, hi], LW, nowMs, !wide);
  const { placed, lanes } = layoutStems(labels, { width: LW });
  const top = 6, axisY = top + Math.max(1, lanes) * LANE_H + 46, H = axisY + 32;
  const g = [];
  for (const m of marks.filter((k) => k.kind === "band")) g.push(s("rect", { class: "ld-band", x: m.x, y: top, width: Math.max(1, m.x2 - m.x), height: axisY - top }));
  for (const [a, b] of ladderZones(lo, hi)) g.push(s("rect", { class: "ld-zone", x: x(a), y: top, width: Math.max(1, x(b) - x(a)), height: axisY - top }, s("title", {}, ZONE_TEXT)));
  for (const m of marks.filter((k) => k.kind === "fair")) g.push(s("line", { class: "ld-fair", x1: m.x, x2: m.x, y1: top, y2: axisY }));
  g.push(s("line", { class: "ld-axis", x1: PAD, x2: LW - PAD, y1: axisY, y2: axisY }));
  const st = tickStep(hi - lo, wide ? 14 : 7);
  for (let t = Math.ceil(lo / st) * st; t <= hi; t += st) {
    g.push(s("line", { class: "ld-tick", x1: x(t), x2: x(t), y1: axisY, y2: axisY + 5 }));
    g.push(s("text", { class: "ld-tl", x: x(t), y: axisY + 26, "text-anchor": "middle" }, `${t}c`));
  }
  // stems first (a stem runs from its label box down to the axis), then the marks, then the boxes and texts on top
  const boxY = (p) => axisY - 40 - (p.lane + 1) * LANE_H + 4;
  for (const p of placed) g.push(s("line", { class: "ld-lead", x1: p.x, x2: p.x, y1: boxY(p) + 20, y2: axisY }));
  for (const m of [...marks].sort((a, b) => Number(Boolean(a.seed)) - Number(Boolean(b.seed)))) { // Seed marks draw last, on top
    if (m.kind === "ours") g.push(s("rect", { class: "ld-ours", x: m.x - 3.5, y: axisY - 14, width: 7, height: 28 }));
    else if (m.kind === "held") g.push(s("rect", { class: "ld-held", x: m.x - 6, y: axisY - 14, width: 12, height: 28 }));
    else if (m.kind === "cancelled") g.push(s("line", { class: "ld-cx", x1: m.x, x2: m.x, y1: axisY - 14, y2: axisY + 14 }));
    else if (m.kind === "ring") g.push(otherShape(m, axisY));
  }
  for (const p of placed) {
    g.push(s("rect", { class: "ld-box", x: p.boxLeft, y: boxY(p), width: p.boxRight - p.boxLeft, height: 20, rx: 1 }));
    g.push(s("text", { class: `ld-l ${p.cls}`, x: p.left, y: boxY(p) + 15 }, p.text));
  }
  const lastKind = row.last?.rec.k;
  const prices = [row.fair != null ? `fair ${cents(row.fair)}` : null, row.ourBid != null ? `our bid ${cents(row.ourBid)}` : null, row.ourAsk != null ? `our ask ${cents(row.ourAsk)}` : null].filter(Boolean);
  const label = `Ladder for ${row.title ?? row.market}: ${lastKind ? kindWord(lastKind) : "no decision yet"}${prices.length ? `. ${prices.join(", ")}` : ""}`;
  return s("svg", { viewBox: `0 0 ${LW} ${H}`, role: "img", "aria-label": label }, ...g);
}

// The header line from the live book: the axis range, the best buy offer, the sell side. A past record has no book, so it says none of it.
export function ladderLine(row, auto, nowMs = Date.now()) {
  const [lo, hi] = ladderRange(row, auto, nowMs);
  const parts = [`YES price ${lo}c to ${hi}c`];
  if (row.hasBook) {
    parts.push(typeof row.venueBid === "number" ? `best buy offer ${cents(row.venueBid)}${row.seed ? " (Seed)" : ""}` : "no buy offers");
    parts.push(typeof row.venueAsk === "number" ? `best sell offer ${cents(row.venueAsk)}` : "no sell offers");
  }
  return parts.join(" \u00b7 ");
}

const withClass = (el, c) => { el.setAttribute("class", c); return el; };
const legendBase = (u) => [["fair", "fair price"], ...(u ? [["band", `give or take ${cents(u)}`]] : []), ["ours", "our order"], ["held", "held back"], ["cancelled", "cancelled"], ["ring seed", "Seed order (Prism\u2019s own)"]];
export function ladderView(row, { auto = false, wide = false, nowMs = Date.now() } = {}) {
  const notes = (row.held ?? []).map((hd) => {
    const why = plainReason({ code: hd.code });
    return why ? h("p", { class: `ld-note${wide ? " ld-narrow" : ""}` }, `${hd.side ? `${hd.side} ` : ""}held: ${why}`) : null;
  });
  const [zlo, zhi] = ladderRange(row, auto, nowMs);
  const others = otherMarks(row);
  const outside = others.shown.filter((g) => g.price < zlo || g.price > zhi);
  others.shown = others.shown.filter((g) => !outside.includes(g));
  const theirs = outside.filter((g) => !g.seed), seedsOut = outside.filter((g) => g.seed); // the Seed's orders are Prism's own: never in the sum of other traders
  const outN = theirs.reduce((a, g) => a + g.n, 0), outUsd = r2(theirs.reduce((a, g) => a + g.usd, 0));
  const seedN = seedsOut.reduce((a, g) => a + g.n, 0), seedUsd = r2(seedsOut.reduce((a, g) => a + g.usd, 0));
  const has = (side, seed) => others.shown.some((g) => g.side === side && g.seed === seed);
  const legend = [...legendBase(row.u), ...(ladderZones(zlo, zhi).length ? [["zone", ZONE_TEXT]] : []), ...(has("bid", false) ? [["ring", "other traders\u2019 bids (ring)"]] : []), ...(has("ask", false) ? [["diamond", "other traders\u2019 asks (diamond)"]] : []), ...(others.shown.some((g) => g.side === "order" && !g.seed) ? [["square", "other traders\u2019 orders, side unknown (square)"]] : [])];
  const moreN = others.hiddenN + outN, moreUsd = r2(others.hiddenUsd + outUsd);
  const why = outN && others.hiddenN ? "outside this price range or farther from the fair price" : outN ? "outside this price range" : "farther from the fair price";
  const more = moreN ? h("p", { class: "ld-note" }, `+${moreN} more orders of other traders (not ours), ${why} (USD ${usdText(moreUsd)})`) : null;
  const seedMore = seedN ? h("p", { class: "ld-note" }, `+${seedN} more Seed ${seedN === 1 ? "order" : "orders"} (Prism\u2019s own), outside this price range (USD ${usdText(seedUsd)})`) : null;
  return h("div", { class: "ld" },
    h("p", { class: "ld-line small" }, ladderLine(row, auto, nowMs)),
    ...(wide ? [withClass(ladderSvg(row, { auto, wide: true, nowMs }), "ld-wide"), withClass(ladderSvg(row, { auto, nowMs }), "ld-narrow")] : [ladderSvg(row, { auto, nowMs })]),
    notes, more, seedMore,
    h("ul", { class: "ld-legend" }, legend.map(([k, t]) => h("li", {}, h("span", { class: `sw ${k}` }), t))));
}

// Right-edge labels: keep each one LABEL_GAP below the last (12f S1), then pull the stack back up if it ran past `max`.
const LABEL_GAP = 22; // a chip is 18 units tall
function spreadLabels(labels, min, max) {
  const out = labels.map((l) => ({ ...l })).sort((a, b) => a.y - b.y);
  out.forEach((l, i) => { l.y = Math.max(l.y, i === 0 ? min : out[i - 1].y + LABEL_GAP); });
  for (let i = out.length - 1; i >= 0; i--) {
    const cap = i === out.length - 1 ? max : out[i + 1].y - LABEL_GAP;
    if (out[i].y > cap) out[i].y = cap;
  }
  return out;
}

// Pure: place label boxes so none overlaps another label, a tile or a drawn line. `items`: [{ id, w, h, cands: [{x, y}] }] with (x, y) the box's top-left,
// candidates in order of preference. `obstacles`: [{ x, y, w, h }] (lines are thin boxes). Greedy; an item that fits nowhere takes its first candidate
// and is flagged `clash: true` (the caller can then drop the label rather than print over something).
export const boxesHit = (a, b, pad = 1.5) => a.x < b.x + b.w + pad && b.x < a.x + a.w + pad && a.y < b.y + b.h + pad && b.y < a.y + a.h + pad;
export function layoutBoxes(items, obstacles = [], { minX = -Infinity, maxX = Infinity, minY = -Infinity, maxY = Infinity } = {}) {
  const taken = [...obstacles];
  return items.map((it) => {
    const fits = (c) => { const b = { x: c.x, y: c.y, w: it.w, h: it.h }; return b.x >= minX && b.x + b.w <= maxX && b.y >= minY && b.y + b.h <= maxY && !taken.some((o) => boxesHit(b, o)); };
    const hit = it.cands.find(fits);
    const c = hit ?? it.cands[0];
    taken.push({ x: c.x, y: c.y, w: it.w, h: it.h });
    return { id: it.id, x: c.x, y: c.y, w: it.w, h: it.h, clash: !hit };
  });
}
// Candidate spots around an anchor box: right end, left end, then above and below, stepping outwards.
export function spotsAround(ax, ay, aw, ah, w, h, steps = 6) {
  const out = [];
  for (let k = 0; k < steps; k++) {
    const dy = k === 0 ? 0 : (k % 2 ? -1 : 1) * Math.ceil(k / 2) * (h + 2);
    out.push({ x: ax + aw + 3, y: ay + dy }, { x: ax - w - 3, y: ay + dy });
  }
  for (let k = 1; k <= steps; k++) out.push({ x: ax, y: ay - k * (h + 2) }, { x: ax, y: ay + ah + k * (h + 2) - h });
  return out;
}

// The marks under the time axis: "13:58 start" (the first record of the run) and "14:16 you opened the page", each only when its time lies inside the axis.
export function axisMarks({ t0, nowMs, openedMs, startMs }) {
  const inside = (ms) => Number.isFinite(ms) && ms >= t0 && ms <= nowMs;
  const hhmm = (ms) => utc(new Date(ms).toISOString()).slice(0, 5);
  const out = [];
  if (inside(startMs)) out.push({ kind: "start", ms: startMs, text: `${hhmm(startMs)} start` });
  else if (Number.isFinite(startMs) && startMs < t0) out.push({ kind: "start", ms: t0, text: `${t0 - startMs > 120_000 ? "\u25c2 " : ""}${hhmm(startMs)} start` }); // within 2 minutes of the left end it is simply there // before the axis: pinned to the left end, with its real time
  if (inside(openedMs)) out.push({ kind: "opened", ms: openedMs, text: `${hhmm(openedMs)} you opened the page` });
  return out;
}

// Tiles: consecutive Holds of one code on a market collapse into ONE tile ("HOLD x12"). Quote, Reprice, Pull, Refuse and state records
// always get their own tile; a different code or a different kind splits a run. Returns [{ first, last, n, kind, code }] in order.
export function groupMarkers(points) {
  const out = [];
  for (const p of points) {
    const cur = out[out.length - 1];
    // consecutive Holds are ONE tile whatever their codes (real Holds alternate codes record by record); the codes are counted for the hover
    if (p.kind === "hold" && cur && cur.kind === "hold") { cur.last = p; cur.n += 1; cur.codeCount.set(p.code ?? "", (cur.codeCount.get(p.code ?? "") ?? 0) + 1); continue; }
    out.push({ first: p, last: p, n: 1, kind: p.kind, code: p.code, codeCount: new Map([[p.code ?? "", 1]]) });
  }
  return out;
}
// The codes of a tile with their counts, most frequent first: "would_cross x5, venue_seed x3".
export const codeList = (t) => [...t.codeCount].sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0]))).map(([c, n]) => `${c || "no code"} x${n}`).join(", ");
// A big +N is abbreviated ("+1.7k"), so a tile that stands for thousands of records stays narrow.
export const plusText = (n) => (n >= 1000 ? `+${+(n / 1000).toFixed(1)}k` : `+${n}`);
const tileWord = (t, extra = 0) => `${t.kind === "state" ? "STATE" : kindWord(t.kind)} ${t.n > 1 ? `x${t.n}` : `#${t.last.seq}`}${extra ? ` ${plusText(extra)} more` : ""}`; // "+165 more": plain words for a reader

// A tile is flap letters ("QUOTE", the board's own flap component at its smallest size) and then plain text ("#208", "x163 +1 more"). One flap letter is 14 units.
export const FLAP_LETTER = 14, REST_CHAR = 6.8, TILE_GAP = 6, TILE_PAD = 4;
export const tileParts = (t, extra = 0) => ({ word: t.kind === "state" ? "STATE" : kindWord(t.kind), rest: `${t.n > 1 ? `x${t.n}` : `#${t.last.seq}`}${extra ? ` ${plusText(extra)} more` : ""}` });
export const tileWidth = (t, extra = 0) => { const { word, rest } = tileParts(t, extra); return word.length * FLAP_LETTER - 2 + TILE_GAP + rest.length * REST_CHAR + TILE_PAD; };

// Pure: tile lanes, at most `maxLanes`. A tile takes the first lane whose last tile ends before it starts; one that fits in no lane merges into the nearest
// tile that closes its lane, which then reads "... +N" (N records). Returns { placed: [{ tile, cx, w, lane, extra, merged }], lanes }.
export function layoutTiles(tiles, cxOf, { L, R, maxLanes = 3, charW = 7, pad = 12 } = {}) {
  const placed = [], laneEnd = [];
  const widthOf = (t, extra) => tileWidth(t, extra); // the flap word and its plain text (charW and pad are the old single-text sizes)
  const leftOf = (cx, w) => Math.min(Math.max(cx - w / 2, L), R - w);
  for (const t of tiles) {
    const cx = cxOf(t), w = widthOf(t, 0), left = leftOf(cx, w);
    let lane = laneEnd.findIndex((e) => e <= left);
    if (lane < 0 && laneEnd.length < maxLanes) lane = laneEnd.length;
    if (lane >= 0) { placed.push({ tile: t, cx, w, left, lane, extra: 0, merged: [], prevEnd: laneEnd[lane] ?? L, textless: false }); laneEnd[lane] = left + w + 4; continue; }
    // the nearest tile that is the last of its lane (growing it cannot run into a later tile of that lane)
    // A tile merges only into a tile of its OWN kind: a Pull, Refuse or Halted marker is a safety event and never hides inside a Hold group's "+N more", and a
    // Hold group counts Holds only. A tile with no such neighbour opens a lane of its own (beyond the usual three: showing it matters more than the height).
    const closers = placed.filter((p) => p.tile.kind === t.kind && placed.every((q) => q === p || q.lane !== p.lane || q.cx < p.cx));
    if (!closers.length) { placed.push({ tile: t, cx, w, left, lane: laneEnd.length, extra: 0, merged: [], prevEnd: L, textless: false }); laneEnd.push(left + w + 4); continue; }
    // A tile grows to the right to say "+N". It may be pushed left only as far as the end of the tile before it in its lane; one that cannot grow
    // that way is not chosen. If none can, the nearest tile takes the records without growing: its "+N" stays in its title and click, not in its word.
    const grows = (p) => Math.min(p.left, R - widthOf(p.tile, p.extra + t.n)) >= p.prevEnd;
    const nearest = (pool) => pool.reduce((b, p) => (Math.abs(p.cx - cx) < Math.abs(b.cx - cx) ? p : b), pool[0]);
    const roomy = closers.filter(grows);
    const near = nearest(roomy.length ? roomy : closers);
    near.extra += t.n; near.merged.push(t);
    if (roomy.length) {
      near.w = widthOf(near.tile, near.extra);
      near.left = Math.min(near.left, R - near.w);
      laneEnd[near.lane] = Math.max(laneEnd[near.lane], near.left + near.w + 4);
    } else near.textless = true;
  }
  return { placed, lanes: Math.max(1, laneEnd.length) };
}
// Colour roles (design 4d): Quote and Reprice blue, Hold neutral, Pull and Refuse accent.
const tileRole = (t) => (t.kind === "state" || ACCENT_KINDS.has(t.kind) ? "hot" : t.kind === "quote" || t.kind === "reprice" ? "blue" : "neutral");

// Pure: the pieces of a vertical line x, y1..y2 that stay clear of the boxes {x, y, w, h} it would cross: [[from, to], ...]. A line that meets a tile or a time
// text breaks there and goes on below it, so it never cuts another marker's words.
export function lineAround(x, y1, y2, boxes, pad = 1) {
  const hits = boxes.filter((b) => x >= b.x - pad && x <= b.x + b.w + pad && b.y + b.h > y1 && b.y < y2).sort((a, b) => a.y - b.y);
  const out = []; let from = y1;
  for (const b of hits) { if (b.y - pad > from) out.push([from, b.y - pad]); from = Math.max(from, b.y + b.h + pad); }
  if (from < y2) out.push([from, y2]);
  return out;
}

// ---- the 24H strip (design): a dot per stretch of the last 24 hours, never one per record (a real run holds thousands) ----
const DAY_MS = 24 * 3_600_000;
const DAY_RANK = { grey: 0, blue: 1, red: 2 };
const dayRole = (p) => (p.kind === "pull" || p.kind === "refuse" || (p.kind === "state" && p.to === "HALTED") ? "red" : p.kind === "quote" || p.kind === "reprice" ? "blue" : "grey");
// Pure: the records of the last 24 hours in `n` equal stretches, oldest first: [{ i, n, role (the worst: red over blue over grey), newest, first }].
export function dayBuckets(points, nowMs, n = 96) {
  const out = new Map();
  for (const p of points) {
    const t = Date.parse(p.t);
    if (!Number.isFinite(t) || t > nowMs || nowMs - t >= DAY_MS) continue;
    const i = Math.min(n - 1, Math.floor(((t - (nowMs - DAY_MS)) / DAY_MS) * n)), r = dayRole(p);
    const b = out.get(i) ?? { i, n: 0, role: "grey", newest: p, first: p, open: p };
    b.n += 1;
    if (DAY_RANK[r] > DAY_RANK[b.role]) { b.role = r; b.open = p; } else if (r === b.role && p.seq >= b.open.seq) b.open = p; // the dot opens the newest record of the worst kind, never a newer Hold
    if (p.seq >= b.newest.seq) b.newest = p;
    if (p.seq <= b.first.seq) b.first = p;
    out.set(i, b);
  }
  return [...out.values()].sort((a, b) => a.i - b.i);
}
export function dayStripSvg(points, { nowMs = Date.now(), onPick = null, selSeq = null, narrow = false } = {}) {
  const W = narrow ? 440 : 1000, L = narrow ? 36 : 44, R = narrow ? 420 : 800, N = narrow ? 48 : 96;
  const x = (t) => L + ((t - (nowMs - DAY_MS)) / DAY_MS) * (R - L), y = 16, g = [];
  g.push(s("text", { class: "day-label", x: 0, y: y + 4 }, "24H"));
  g.push(s("line", { class: "day-axis", x1: L, x2: R, y1: y, y2: y }));
  const first = Math.ceil((nowMs - DAY_MS) / (6 * 3_600_000)) * 6 * 3_600_000; // the clock's own 6-hour marks, UTC
  for (let t = first; t <= nowMs; t += 6 * 3_600_000) {
    g.push(s("line", { class: "day-tick", x1: x(t), x2: x(t), y1: y - 5, y2: y + 5 }));
    if (R - x(t) >= 56) g.push(s("text", { class: "day-tl", x: x(t), y: y + 24, "text-anchor": "middle" }, utc(new Date(t).toISOString()).slice(0, 5))); // a clock mark right by NOW would print over it
  }
  g.push(s("text", { class: "day-now", x: R, y: y + 24, "text-anchor": "end" }, "NOW"));
  for (const b of dayBuckets(points, nowMs, N)) {
    const cx = L + ((b.i + 0.5) / N) * (R - L), sel = selSeq !== null && selSeq >= b.first.seq && selSeq <= b.newest.seq;
    const clock = (q) => utc(q.t).slice(0, 5);
    const a = s("a", { href: `#receipt=${b.open.seq}`, "data-dot": String(b.open.seq), "data-role": b.role, "data-count": String(b.n), "aria-label": `${b.n} record${b.n === 1 ? "" : "s"}, newest #${b.newest.seq}`, ...(sel ? { "aria-current": "true" } : {}), style: "cursor:pointer" },
      s("title", {}, `${b.n} record${b.n === 1 ? "" : "s"}, ${clock(b.first)} to ${clock(b.newest)} UTC, newest #${b.newest.seq}`),
      sel ? s("circle", { class: "day-sel", cx, cy: y, r: 8 }) : null,
      s("circle", { class: `day-dot ${b.role}`, cx, cy: y, r: narrow ? 3 : 5 }));
    if (onPick) a.addEventListener("click", () => onPick(b.open.seq));
    g.push(a);
  }
  return s("svg", { viewBox: `0 0 ${W} ${y + 32}`, role: "group", "aria-label": "The last 24 hours of this market: one dot per stretch, coloured by the kind of its records. Each opens the receipt of its newest record." }, ...g);
}
export function dayLegend() {
  const sw = (cls, text) => h("span", { class: "day-key" }, h("span", { class: `day-dot ${cls}` }), text);
  return h("p", { class: "small day-legend" }, h("b", {}, "24H \u00b7 click a dot to open its receipt"), " ", sw("blue", "quote, reprice"), sw("grey", "hold"), sw("red", "pull, refuse, halted"));
}

// Timeline of one market (D2): spaced by TIME up to a NOW edge. Word markers per Decision, our orders as labelled lines
// with their age, ghosts of what a Reprice moved and a Pull took away, and a fair price tag at the right edge.
// opts: nowMs (default: the newest point), txUrl (HashScan link of a transaction), live ({bid, ask} from /status).
export function timelineSvg(points, venue, onPick, selSeq = null, opts = {}) {
  // `narrow` (390 px): a 440-unit drawing that fits the width; no depth bars, and the edge labels sit under the axis instead of right of it.
  const narrow = Boolean(opts.narrow);
  const depth = narrow ? null : opts.depth ?? null; // ticket 26: GET /live data. Depth bars sit right of the NOW edge; the edge labels move over.
  const W = narrow ? 440 : depth ? 1100 : 1000, L = narrow ? 36 : 44, R = narrow ? 424 : 800, LBL = depth ? 78 : 8;
  const ms = (p) => Date.parse(p.t);
  const times = points.map(ms).filter(Number.isFinite);
  const nowMs = opts.nowMs ?? (times.length ? Math.max(...times) : Date.now());
  const t0 = times.length ? Math.min(...times, nowMs - 60_000) : nowMs - 60_000;
  const span = Math.max(1000, nowMs - t0);
  const x = (t) => L + 8 + ((Math.min(Math.max(t, t0), nowMs) - t0) / span) * (R - L - 8);
  const px = (p) => x(ms(p));
  const orders = orderLines(points, nowMs, opts.live ?? {});

  // marker lanes: a word marker is as wide as its word; overlapping ones stack
  // at most 3 lanes: a tile that fits in none merges into the nearest tile as "+N" (real runs hold thousands of records)
  const laid = layoutTiles(groupMarkers(points), (t) => px(t.last), { L, R });
  const mk = laid.placed.map((q) => ({ t: q.tile, p: q.tile.last, w: q.w, cx: q.cx, left: q.left, lane: q.lane, extra: q.extra, textless: q.textless, merged: q.merged }));
  const lanes = laid.lanes;
  // a big Hold tile says its time span under it ("04:20 to 06:48"): lanes are then spaced wider so the span meets no tile of the lane below
  const spanOf = (m) => (m.t.kind === "hold" && m.t.n + m.extra >= 10 ? `${utc(m.t.first.t).slice(0, 5)} to ${utc((m.merged.length ? m.merged[m.merged.length - 1].last : m.t.last).t).slice(0, 5)}` : null);
  const PITCH = mk.some((m) => spanOf(m)) ? 36 : 22;
  const TOP = 14 + lanes * PITCH + 8, H = 96, B = TOP + H, AX = B + 32;
  const span0 = (m) => Boolean(spanOf(m)); // a tile with a time span keeps its own row for it
  const tileX = (m) => m.left, tileY = (m) => 8 + m.lane * PITCH;
  // everything drawn inside the plot that a label must stay clear of: boxes {x, y, w, h}
  const obst = mk.map((m) => ({ x: tileX(m), y: tileY(m), w: m.w, h: spanOf(m) ? 33 : 18 }));
  obst.push({ x: R - 1, y: TOP - 6, w: 2, h: B - TOP + 14 }); // the NOW edge
  const ghostItems = [];

  const vals = [];
  for (const p of points) for (const v of [p.f !== undefined && p.u !== undefined ? p.f + p.u : p.f, p.f !== undefined && p.u !== undefined ? p.f - p.u : p.f, p.b, p.a]) if (typeof v === "number") vals.push(v);
  for (const v of [venue?.venueBid, venue?.venueAsk]) if (typeof v === "number") vals.push(v);
  for (const sd of [orders.bid, orders.ask]) for (const gh of sd.ghosts) vals.push(gh.price);
  const liveFair = typeof opts.depth?.fair?.fair === "number" ? { f: probToCents(opts.depth.fair.fair), u: typeof opts.depth.fair.u === "number" ? probToCents(opts.depth.fair.u) : undefined } : null;
  if (liveFair) vals.push(liveFair.f);
  const lo = vals.length ? Math.max(0, Math.floor(Math.min(...vals) - 4)) : 0;
  const hi = vals.length ? Math.min(100, Math.ceil(Math.max(...vals) + 4)) : 100;
  const range = Math.max(8, hi - lo);
  const y = (c) => TOP + ((lo + range - c) / range) * H;
  const g = [];
  const step = range > 40 ? 20 : range > 16 ? 10 : 5;
  for (let t = Math.ceil(lo / step) * step; t <= lo + range; t += step) {
    g.push(s("line", { x1: L, x2: R, y1: y(t), y2: y(t), style: `stroke:${INK2};stroke-opacity:0.25` }));
    g.push(s("text", { x: L - 6, y: y(t) + 4, "text-anchor": "end" }, `${t}c`));
  }

  // The fair line is drawn only where records carry an f. A record without one is a gap, never 0; the line is never drawn
  // straight across a gap longer than one tick, and the live fair at NOW joins only from a record within one tick.
  const GAP_MS = (opts.tickMs ?? 10_000) * 1.5;
  const fPts = points.filter((p) => typeof p.f === "number" && Number.isFinite(p.f));
  const lastF = liveFair ?? fPts[fPts.length - 1]; // the agent's own newest fair price (/status): never recomputed here
  const used = [...new Set(fPts.flatMap((p) => p.ref ?? []))], rejected = [...new Set(fPts.flatMap((p) => p.rj ?? []))];
  const fairTitle = `Fair price. Used: ${used.length ? used.join(", ") : "none recorded"}. Rejected: ${rejected.length ? rejected.join(", ") : "none"}.`;
  const segs = [];
  for (const p of fPts) {
    const cur = segs[segs.length - 1];
    if (cur && ms(p) - ms(cur[cur.length - 1]) <= GAP_MS) cur.push(p);
    else segs.push([p]);
  }
  const endX = x(nowMs);
  segs.forEach((seg, i) => {
    const last = seg[seg.length - 1];
    const reachesNow = i === segs.length - 1 && nowMs - ms(last) <= GAP_MS;
    const tail = reachesNow ? { f: liveFair ? liveFair.f : last.f, u: liveFair ? liveFair.u : last.u } : null;
    // the give-or-take band, kept inside the plot (a wide band is cut at the plot edge, never drawn outside it)
    const yb = (c) => Math.min(B, Math.max(TOP, y(c)));
    const up = seg.map((p) => `${px(p)},${yb(p.f + (p.u ?? 0))}`);
    const dn = seg.map((p) => `${px(p)},${yb(p.f - (p.u ?? 0))}`).reverse();
    if (tail) { up.push(`${endX},${yb(tail.f + (tail.u ?? 0))}`); dn.unshift(`${endX},${yb(tail.f - (tail.u ?? 0))}`); }
    if (up.length > 1) g.push(s("polygon", { class: "tl-band", points: [...up, ...dn].join(" "), style: "fill:var(--fair-band)" }));
    else if (typeof seg[0].u === "number" && seg[0].u > 0) { // one record alone (no line to widen): its band is a bar round its fair price
      const top = yb(seg[0].f + seg[0].u), bot = yb(seg[0].f - seg[0].u);
      g.push(s("rect", { class: "tl-band tl-band-bar", x: px(seg[0]) - 4, y: top, width: 8, height: Math.max(1, bot - top), style: "fill:var(--fair-band);stroke:var(--fair);stroke-width:1" },
        s("title", {}, `Fair ${cents(seg[0].f)}, give or take ${cents(seg[0].u)}`)));
    }
    g.push(s("polyline", { "data-fair": "1", points: [...seg.map((p) => `${px(p)},${y(p.f)}`), ...(tail ? [`${endX},${y(tail.f)}`] : [])].join(" "), fill: "none", "stroke-dasharray": "6 4", "stroke-width": 1.5, style: "stroke:var(--fair)" },
      s("title", {}, fairTitle)));
  });
  // a dot per record only while there are few (a real run has thousands: the dots would melt into a ribbon); then the thin dashed line and its band speak
  const DOT_MAX = 60;
  if (fPts.length <= DOT_MAX) for (const p of fPts) { g.push(s("circle", { class: "tl-fairdot", cx: px(p), cy: y(p.f), r: 2.5, style: "fill:var(--fair)" })); obst.push({ x: px(p) - 3, y: y(p.f) - 3, w: 6, h: 6 }); }
  for (const seg of segs) for (let i = 1; i < seg.length; i++) {
    const [ax, ay, bx, by] = [px(seg[i - 1]), y(seg[i - 1].f), px(seg[i]), y(seg[i].f)];
    obst.push({ x: Math.min(ax, bx), y: Math.min(ay, by) - 1.5, w: Math.abs(bx - ax), h: Math.abs(by - ay) + 3 });
  }
  if (liveFair && !(segs.length && nowMs - ms(fPts[fPts.length - 1]) <= GAP_MS)) {
    g.push(s("circle", { "data-fair-now": "1", cx: endX, cy: y(liveFair.f), r: 3, style: "fill:var(--fair)" }, s("title", {}, "Fair price now, from the agent's status. No record line leads to it.")));
  }

  const edge = [], chips = [];
  const orderGroup = (name, sd) => {
    const grp = s("g", { "data-order": name });
    for (const seg of sd.segments) {
      obst.push({ x: x(seg.from), y: y(seg.price) - 2, w: Math.max(1, x(seg.to ?? nowMs) - x(seg.from)), h: 4 });
      grp.append(s("line", { x1: x(seg.from), x2: x(seg.to ?? nowMs), y1: y(seg.price), y2: y(seg.price), "stroke-width": 3, ...(name === "ask" ? { "stroke-dasharray": "8 3" } : {}), style: "stroke:var(--ours)" }));
    }
    if (sd.standing) {
      const st = sd.standing, age = nowMs - st.sinceMs;
      grp.append(s("title", {}, `our ${name} ${cents(st.price)}: standing ${Math.round(age / 60000)} min · repriced ${st.repriced}× · ${opts.mode === "LIVE" ? "HCS" : "record"} #${st.seq}`));
      const word = `OUR ${name.toUpperCase()} ${cents(st.price)}`, ageWord = ageText(age);
      if (narrow) edge.push({ y: y(st.price) + 4, text: `${word} \u00b7 ${ageWord}`, style: `fill:${INK};font-weight:600` });
      else chips.push({ name, price: st.price, word, ageWord });
    }
    g.push(grp);
    for (const gh of sd.ghosts) {
      const gx = x(gh.atMs), word = gh.kind === "moved" ? `MOVED ${gh.dir === "up" ? "↑" : "↓"} ${cents(gh.delta)}` : `WITHDRAWN ${cents(gh.price)}`;
      const gend = Math.min(R, gx + 70), gy = y(gh.price);
      g.push(s("line", { x1: gx, x2: gend, y1: gy, y2: gy, "stroke-dasharray": "3 3", "stroke-width": 2, style: `stroke:${INK2}` }, s("title", {}, word)));
      obst.push({ x: gx, y: gy - 2, w: Math.max(1, gend - gx), h: 4 });
      // the word is placed after every line and tile is known, so it never lands on one (see layoutBoxes)
      const link = Boolean(gh.tx && opts.txUrl);
      const w = (word.length + (link ? 24 : 0)) * 5.4 + 4;
      ghostItems.push({ id: ghostItems.length, w, h: 11, word, link, tx: gh.tx, pulled: gh.kind === "pulled", cands: spotsAround(gx, gy - 5.5, gend - gx, 11, w, 11) });
    }
  };
  orderGroup("bid", orders.bid);
  orderGroup("ask", orders.ask);
  // our orders as chips on their lines, right end: a brown chip with the order and an outlined age chip; chips of two close lines step apart
  const CHIP_H = 18, CHIP_CW = 7.2;
  const chipBoxes = [];
  for (const c of chips.sort((a, b) => y(a.price) - y(b.price))) {
    const aw = c.ageWord.length * CHIP_CW + 10, ow = c.word.length * CHIP_CW + 12;
    let cy = y(c.price) - CHIP_H / 2;
    while (chipBoxes.some((q) => cy < q.y + CHIP_H + 2 && q.y < cy + CHIP_H + 2)) cy += CHIP_H + 2;
    chipBoxes.push({ y: cy });
    const ax = R - 4 - aw, ox = ax - 3 - ow;
    g.push(s("rect", { class: "tl-chip tl-chip-ours", x: ox, y: cy, width: ow, height: CHIP_H, rx: 1 }, s("title", {}, `${c.word}, standing ${c.ageWord}`)),
      s("text", { class: "tl-chip-text", x: ox + ow / 2, y: cy + 13, "text-anchor": "middle" }, c.word),
      s("rect", { class: "tl-chip tl-chip-age", x: ax, y: cy, width: aw, height: CHIP_H, rx: 1 }),
      s("text", { class: "tl-chip-agetext", x: ax + aw / 2, y: cy + 13, "text-anchor": "middle" }, c.ageWord));
    obst.push({ x: ox, y: cy, w: R - 4 - ox, h: CHIP_H });
  }
  if (typeof venue?.venueBid === "number") {
    const venueWord = `Prism best buy offer: ${cents(venue.venueBid)}${venue.seed ? " (Seed)" : ""}${venue.stale ? ` as of ${venue.asOf}` : ""}`;
    const series = (opts.venueSeries ?? [{ ms: nowMs, price: venue.venueBid, seed: venue.seed }]).filter((q) => q.ms >= t0 && q.ms <= nowMs);
    if (narrow || !series.length) edge.push({ y: y(venue.venueBid) + 4, text: venueWord });
    else {
      // rings over time at the price the page read, joined by a thin purple line (a step where the price moved); the chip names the first one
      const own = [...series];
      g.push(s("polyline", { class: "tl-other-line", points: own.flatMap((q, i) => [...(i ? [`${x(q.ms)},${y(own[i - 1].price)}`] : []), `${x(q.ms)},${y(q.price)}`]).join(" "), fill: "none" }));
      // a ring only where the last drawn one is at least 14 units away (a short stay on a long axis would melt into one smear); the newest is always drawn
      let lastX = -Infinity;
      own.forEach((q, i) => { if (x(q.ms) - lastX >= 14 || i === own.length - 1) { lastX = x(q.ms); g.push(s("circle", { class: "tl-other-ring", cx: lastX, cy: y(q.price), r: 4 }, s("title", {}, `${q.seed ? "Seed" : "best"} bid ${cents(q.price)} at ${utc(new Date(q.ms).toISOString())}`))); } });
      obst.push({ x: L, y: y(own[0].price) - 5, w: R - L, h: 10 });
      const first = own[0], word = `${first.seed ? "SEED" : "BEST"} BID ${cents(first.price)}`, cw = word.length * 7.2 + 12;
      const cx0 = Math.min(Math.max(x(first.ms) - 6, L), R - cw - 4), cy0 = y(first.price) + 8;
      g.push(s("rect", { class: "tl-seedchip", x: cx0, y: cy0, width: cw, height: 18, rx: 1 }, s("title", {}, venueWord)), s("text", { class: "tl-seedchip-text", x: cx0 + cw / 2, y: cy0 + 13, "text-anchor": "middle" }, word));
      obst.push({ x: cx0, y: cy0, w: cw, h: 18 });
      const ow = "OTHER BUYERS".length * 8.6; // bold, letter-spaced
      g.push(s("text", { class: "tl-other-label", x: R - 12, y: y(own[own.length - 1].price) - 12, "text-anchor": "end" }, "OTHER BUYERS"));
      obst.push({ x: R - 12 - ow, y: y(own[own.length - 1].price) - 22, w: ow, h: 12 });
    }
  }
  edge.push({ y: B - 2, text: `Prism best sell offer: ${typeof venue?.venueAsk === "number" ? cents(venue.venueAsk) : "none"}` });
  if (lastF) edge.push({ y: y(lastF.f) + 4, text: `FAIR ${cents(lastF.f)}${lastF.u !== undefined ? ` ± ${cents(lastF.u)}` : ""}`, style: "fill:var(--fair);font-weight:700", chip: true });
  // marks under the axis: "start" and "you opened the page", in lanes so their words never meet
  const axMarks = axisMarks({ t0, nowMs, openedMs: opts.openedMs, startMs: opts.startMs });
  const placedMarks = layoutLabels(axMarks.map((m, i) => ({ id: i, x: x(m.ms), text: m.text, cls: m.kind })), { width: R }); // the words stay left of the NOW edge: the depth note and the NOW label are there
  const markH = placedMarks.placed.length ? 14 * placedMarks.lanes : 0;
  for (const p of placedMarks.placed) {
    g.push(s("line", { class: "tl-mark", x1: p.x, x2: p.x, y1: AX, y2: AX + 4 + p.lane * 14 })); // starts under the time labels, never through one
    g.push(s("text", { class: `tl-markword ${p.cls}`, x: p.left, y: AX + 14 + p.lane * 14 }, p.text));
  }
  let edgeRows = 0;
  if (narrow) { // no room right of the plot: the edge facts are listed under the time axis, one per row, top price first
    const rows = [...edge].sort((a, b) => a.y - b.y);
    edgeRows = rows.length;
    rows.forEach((e, i) => g.push(s("text", { class: "tl-edgerow", x: L, y: AX + markH + 18 + i * 15, ...(e.style ? { style: e.style } : {}) }, e.text)));
  } else for (const { y: ly, text, style, chip } of spreadLabels(edge, TOP + 4, B + 8)) {
    if (chip) g.push(s("rect", { class: "tl-fairchip", x: R + LBL - 6, y: ly - 13, width: text.length * 7.2 + 12, height: 18, rx: 1 })); // the fair price: a blue outlined chip at the right edge
    g.push(s("text", { x: R + LBL, y: ly, ...(style ? { style } : {}) }, text));
  }

  // ghost words, now that every line and tile is known: each takes the first spot that touches nothing; one that fits nowhere is left to its line's title
  for (const p of layoutBoxes(ghostItems, obst, { minX: L + 2, maxX: R - 2, minY: TOP - 4, maxY: B + 6 })) {
    if (p.clash) continue;
    const gi = ghostItems[p.id];
    const label = s("text", { class: "tl-ghost", x: p.x, y: p.y + p.h - 2, style: `font-size:10px;fill:${gi.pulled ? ACC : INK2}` }, `${gi.word}${gi.link ? " · " : ""}`);
    if (gi.link) label.append(s("a", { href: opts.txUrl(gi.tx), target: "_blank", rel: "noopener" }, "cancelled on Hedera ↗"));
    g.push(label);
  }

  // venue depth on the side (ticket 26): bids filled, asks outlined, one bar per public level on the price scale
  const book = depth?.book;
  let seedShown = false;
  const inScale = (lv) => lv[0] >= lo && lv[0] <= lo + range;
  const shownLv = book ? { bid: (book.bids ?? []).filter(inScale), ask: (book.asks ?? []).filter(inScale) } : null;
  if (shownLv && shownLv.bid.length + shownLv.ask.length > 0) {
    const maxUsd = Math.max(...shownLv.bid.concat(shownLv.ask).map((lv) => lv[1]));
    const grp = s("g", { "data-depth-group": "1" });
    for (const side of ["bid", "ask"]) {
      for (const [c, usd] of shownLv[side]) {
        const w = Math.max(2, (usd / maxUsd) * 64);
        grp.append(s("rect", { "data-depth": side, x: R + 6, y: y(c) - 2.5, width: w, height: 5, class: side === "bid" ? "depth-bid" : "depth-ask" }, s("title", {}, `venue ${side === "bid" ? "bid" : "ask"} ${cents(c)}: USD ${usd}`)));
        // the Seed level: a ring at the end of the bar, ONLY where the newest venue_seed record's price equals this level's price exactly
        if ((opts.seedLevels ?? []).some((sl) => sl.side === side && Math.abs(c - sl.price) < 0.005)) {
          seedShown = true;
          grp.append(s("circle", { class: "depth-seed", cx: R + 6 + w + 7, cy: y(c), r: 4.5 }, s("title", {}, `${side === "bid" ? "bid" : "ask"} ${cents(c)}: includes the seed order`)));
        }
      }
    }
    g.push(grp);
    const off = (book.bids ?? []).length + (book.asks ?? []).length - shownLv.bid.length - shownLv.ask.length;
    g.push(s("text", { x: R + 6, y: AX + 10, class: "depth-cap" }, `other buyers filled, other sellers outlined${off ? ` · ${off} level${off === 1 ? "" : "s"} off the scale` : ""}`));
  }

  if (seedShown) g.push(s("text", { x: R + 6, y: AX + 22, class: "depth-cap depth-seedcap" }, "ring: includes the seed order"));

  // the NOW edge
  g.push(s("line", { "data-now": "1", x1: R, x2: R, y1: TOP - 6, y2: B + 8, "stroke-width": 2, style: `stroke:${INK}` }));

  // Drop lines go in first and tiles and spans after them, so a line (the selected one is solid) runs BEHIND every tile and span and never cuts a tile word.
  const dropLines = [], tileEls = [], spanEls = [];
  const lineBoxes = mk.flatMap((m) => [{ of: m, x: tileX(m), y: tileY(m), w: m.w, h: 18 }, ...(spanOf(m) ? [{ of: m, x: tileX(m) + m.w / 2 - spanOf(m).length * 2.7, y: tileY(m) + 21, w: spanOf(m).length * 5.4, h: 12 }] : [])]);
  for (const m of mk) {
    const p = m.p, t = m.t;
    const role = tileRole(t), hot = role === "hot";
    const parts = tileParts(t, m.textless ? 0 : m.extra), word = tileWord(t, m.textless ? 0 : m.extra);
    const group = t.n > 1;
    const clock = (q) => utc(q.t);
    const newest = m.merged.length ? m.merged[m.merged.length - 1].last : p; // a click opens the newest record the tile stands for
    const tail = m.extra ? `, ${plusText(m.extra)} more records (${m.extra} exactly) up to #${newest.seq}` : "";
    const label = group ? `${t.n} holds (${codeList(t)}), ${clock(t.first)} to ${clock(t.last)}, newest #${p.seq}${tail}` : `${p.kind === "state" ? `state to ${p.to}` : kindWord(p.kind)} #${p.seq}${tail}`;
    const sel = selSeq !== null && selSeq >= t.first.seq && selSeq <= newest.seq;
    const rx = tileX(m), ry = tileY(m);
    const a = s("a", { href: `#receipt=${newest.seq}`, "data-tile": String(newest.seq), "data-word": word, "data-cx": String(+m.cx.toFixed(2)), ...(group || m.extra ? { "data-count": String(t.n + m.extra) } : {}), "aria-label": label, ...(sel ? { "aria-current": "true" } : {}), style: "cursor:pointer" },
      s("title", {}, group ? label : `${label}${p.code ? `, ${p.code}` : ""}`),
      // the selected tile keeps its kind colour (a Hold stays neutral): selection is its own cue, an outline round the tile and a solid drop line
      sel ? s("rect", { class: "tile-sel", x: rx - 3, y: ry - 3, width: m.w + 6, height: 24, "stroke-width": 2, style: "fill:none;stroke:var(--ink)" }) : null,
      // the board's flap component, smallest size, in the kind's colour; the rest ("#208", "x163 +1 more") is plain text beside it
      s("foreignObject", { x: rx, y: ry, width: m.w, height: 18, class: "tile-fo" },
        h("div", { class: "tile-flap" }, flap(parts.word, { size: "xs", accent: hot, blue: role === "blue", neutral: role === "neutral" }), h("span", { class: "tile-rest" }, parts.rest))));
    if (onPick) a.addEventListener("click", () => onPick(newest.seq));
    const clear = lineBoxes.filter((b) => b.of !== m); // another marker's tile and time text: the line breaks there
    for (const [a0, b0] of lineAround(m.cx, ry + (span0(m) ? 34 : 18), B, clear)) {
      dropLines.push(s("line", { class: "tile-drop", x1: m.cx, x2: m.cx, y1: a0, y2: b0, "stroke-dasharray": "2 3", style: `stroke:${INK2};stroke-opacity:0.5` }));
      if (sel) dropLines.push(s("line", { class: "tile-sel-line", x1: m.cx, x2: m.cx, y1: a0, y2: b0, "stroke-width": 2, style: "stroke:var(--ink)" }));
    }
    tileEls.push(a);
    const span = spanOf(m);
    if (span) spanEls.push(s("text", { class: "tl-span", x: rx + m.w / 2, y: ry + 31, "text-anchor": "middle", style: "font-size:10px" }, span));
  }
  g.push(...dropLines, ...tileEls, ...spanEls);

  // time axis: five ticks spaced by time, then NOW
  const ticks = narrow ? 4 : 5; // the narrow drawing keeps one tick fewer so the NOW label never meets the last tick
  for (let i = 0; i < ticks; i++) {
    const t = t0 + (span * i) / ticks;
    g.push(s("text", { x: x(t), y: AX - 8, "text-anchor": "middle" }, utc(new Date(t).toISOString())));
  }
  g.push(s("text", { class: "tl-now", x: narrow ? W - 2 : R, y: AX - 8, "text-anchor": narrow ? "end" : "middle", style: "font-weight:700" }, `NOW ${utc(new Date(nowMs).toISOString())}`)); // narrow: ends inside the drawing, never cut
  g.push(s("line", { x1: L, x2: R, y1: B + 8, y2: B + 8, style: `stroke:${INK}` }));

  // the crosshair (item 2b): lines for the pointer, snapping to our standing orders and the fair price
  const viewH = (narrow ? AX + markH + 18 + Math.max(0, edgeRows - 1) * 15 + 10 : AX + 10 + markH + (seedShown ? 14 : 0)); // trimmed to content: the reading moved to the title row
  const lines = [["bid", "our bid", orders.bid.standing?.price], ["ask", "our ask", orders.ask.standing?.price], ["fair", "fair", lastF?.f]]
    .filter(([, , price]) => typeof price === "number" && Number.isFinite(price)).map(([id, name, price]) => ({ id, name, price }));
  const geom = { L, R, plotL: L + 8, TOP, B, H, AX, lo, range, t0, span, lines, viewW: W, viewH, xOfMs: x };
  const layer = crosshairLayer(geom, opts.onReading ?? null);
  g.push(layer.group, layer.readout);
  const svg = s("svg", { viewBox: `0 0 ${W} ${viewH}`, role: "group", tabindex: "0", "aria-label": "Market timeline: fair price with its band, our orders with their age, one marker per decision, spaced by time to now. Arrow keys move between records." }, ...g);
  const marks = marksOf(points, geom, (p) => `${p.kind === "state" ? "STATE" : kindWord(p.kind)} #${p.seq}`);
  wireCrosshair(svg, geom, layer, { marks, selSeq, memo: opts.crosshairMemo ?? null });
  svg.xhGeom = geom;
  return svg;
}
