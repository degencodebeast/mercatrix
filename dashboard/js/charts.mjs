// SVG ladder (1.4 #1) and timeline (1.4 #2). Drawn from rows built by model.mjs; all text via text nodes.
import { h, s } from "./dom.mjs";
import { cents, kindWord, ACCENT_KINDS, orderLines, ageText, probToCents, plainReason } from "./model.mjs";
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
    const w = it.text.length * charW;
    const left = Math.max(0, Math.min(it.x - w / 2, width - w));
    let lane = 0;
    while (placed.some((p) => p.lane === lane && left < p.right + gap && p.left < left + w + gap)) lane++;
    placed.push({ ...it, left, right: left + w, lane });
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

function ladderRange(row, auto, nowMs = Date.now()) {
  if (!auto) return [0, 100];
  const vals = [];
  if (typeof row.fair === "number") vals.push(row.fair + (row.u ?? 0), row.fair - (row.u ?? 0));
  for (const v of [row.ourBid, row.ourAsk, cancelledMark(row, nowMs)?.price, ...(row.held ?? []).map((x) => x.price), ...otherMarks(row).shown.map((o) => o.price)]) if (typeof v === "number") vals.push(v);
  if (!vals.length) return [0, 100];
  let lo = Math.max(0, Math.floor(Math.min(...vals) - 3));
  let hi = Math.min(100, Math.ceil(Math.max(...vals) + 3));
  if (hi - lo < 10) { const mid = (hi + lo) / 2; lo = Math.max(0, Math.round(mid - 5)); hi = Math.min(100, lo + 10); lo = Math.max(0, hi - 10); }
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
  const seeds = all.filter((g) => g.seed), others = all.filter((g) => !g.seed);
  const shown = [...seeds, ...others.slice(0, Math.max(0, cap - seeds.length))].sort((a, b) => a.dist - b.dist || a.price - b.price);
  const hidden = others.slice(Math.max(0, cap - seeds.length));
  return { shown, hiddenN: hidden.reduce((a, g) => a + g.n, 0), hiddenUsd: r2(hidden.reduce((a, g) => a + g.usd, 0)), hiddenDist: hidden.map((g) => g.dist) };
}
const sideWord = (side, n) => (side === "order" ? (n === 1 ? "order" : "orders") : n === 1 ? side : `${side}s`);
const groupText = (g) => (g.seed
  ? `${g.n > 1 ? `${g.n} Seed ${sideWord(g.side, g.n)}` : `Seed ${g.side}`} ${cents(g.price)}${g.n > 1 ? ` · USD ${usdText(g.usd)}` : ""}`
  : `${g.n} ${sideWord(g.side, g.n)} ${cents(g.price)} · USD ${usdText(g.usd)}`);

// What the ladder draws, from the row alone: { lo, hi, marks, labels }. Mark kinds: band, fair, ours, held, cancelled, ring.
function ladderMarks(row, [lo, hi], W = LW, nowMs = Date.now()) {
  const x = (c) => PAD + ((Math.max(lo, Math.min(hi, c)) - lo) / (hi - lo)) * (W - 2 * PAD);
  const marks = [], labels = [];
  const add = (kind, price, text, extra = {}) => { marks.push({ kind, x: x(price), ...extra }); if (text) labels.push({ id: labels.length, x: x(price), text, cls: kind }); };
  if (typeof row.fair === "number") {
    const u = row.u ?? 0;
    if (u) marks.push({ kind: "band", x: x(row.fair - u), x2: x(row.fair + u) });
    add("fair", row.fair, `fair ${cents(row.fair)}`);
    if (u) labels.push({ id: labels.length, x: x(row.fair + u), text: `give or take ${cents(u)}`, cls: "band" });
  }
  if (typeof row.ourBid === "number") add("ours", row.ourBid, `our bid ${cents(row.ourBid)}`);
  if (typeof row.ourAsk === "number") add("ours", row.ourAsk, `our ask ${cents(row.ourAsk)}`);
  for (const hd of row.held ?? []) if (typeof hd.price === "number") add("held", hd.price, `${hd.side ?? "order"} ${cents(hd.price)} held`);
  const cm = cancelledMark(row, nowMs);
  if (cm) add("cancelled", cm.price, `${cm.side} ${cents(cm.price)} cancelled${cm.age ? ` ${cm.age}` : ""}`);
  for (const g of otherMarks(row).shown) add("ring", g.price, groupText(g), { seed: g.seed, usd: g.usd, side: g.side, n: g.n });
  return { marks, labels, x };
}

// Bid: ring on the lower row. Ask: diamond on the upper row. Side unknown: square. Seed marks are filled. Shape carries the side; colour does not.
function otherShape(m, axisY) {
  const cls = `ld-ring${m.seed ? " seed" : ""}`;
  const tip = s("title", {}, `${m.seed ? "Seed order" : "other traders"}: ${m.n} ${sideWord(m.side, m.n)}, USD ${usdText(m.usd)}`);
  if (m.side === "ask") { const cy = axisY - 26, r = m.seed ? 3.5 : 7; return s("polygon", { class: `${cls} ld-diamond`, points: `${m.x},${cy - r} ${m.x + r},${cy} ${m.x},${cy + r} ${m.x - r},${cy}` }, tip); }
  if (m.side === "order") return s("rect", { class: `${cls} ld-square`, x: m.x - (m.seed ? 3 : 5.5), y: axisY - (m.seed ? 15 : 17.5), width: m.seed ? 6 : 11, height: m.seed ? 6 : 11 }, tip);
  return s("circle", { class: cls, cx: m.x, cy: axisY - 12, r: m.seed ? 3 : 7 }, tip); // the Seed is a small filled dot: it sits inside a ring of other bids at the same price, never hidden by it
}

const tickStep = (range) => [1, 2, 5, 10, 20, 25].find((st) => range / st <= 7) ?? 25;

// `wide` draws on a 1100-unit axis for a card that spans the page; the text keeps its size, so the marks spread out.
export const LADDER_W = 480, LADDER_W_WIDE = 1100;
export function ladderSvg(row, { auto = false, wide = false, nowMs = Date.now() } = {}) {
  const LW = wide ? LADDER_W_WIDE : LADDER_W;
  const [lo, hi] = ladderRange(row, auto, nowMs);
  const { marks, labels, x } = ladderMarks(row, [lo, hi], LW, nowMs);
  const { placed, lanes } = layoutLabels(labels, { width: LW });
  const top = 6 + Math.max(1, lanes) * LANE_H, axisY = top + 40, H = axisY + 26;
  const g = [];
  for (const m of marks.filter((k) => k.kind === "band")) g.push(s("rect", { class: "ld-band", x: m.x, y: top, width: Math.max(1, m.x2 - m.x), height: axisY - top }));
  g.push(s("line", { class: "ld-axis", x1: PAD, x2: LW - PAD, y1: axisY, y2: axisY }));
  const st = tickStep(hi - lo);
  for (let t = Math.ceil(lo / st) * st; t <= hi; t += st) {
    g.push(s("line", { class: "ld-tick", x1: x(t), x2: x(t), y1: axisY, y2: axisY + 5 }));
    g.push(s("text", { class: "ld-tl", x: x(t), y: axisY + 20, "text-anchor": "middle" }, `${t}c`));
  }
  for (const m of [...marks].sort((a, b) => Number(Boolean(a.seed)) - Number(Boolean(b.seed)))) { // Seed marks draw last, on top
    if (m.kind === "fair") g.push(s("line", { class: "ld-fair", x1: m.x, x2: m.x, y1: top, y2: axisY }));
    else if (m.kind === "ours") g.push(s("rect", { class: "ld-ours", x: m.x - 3, y: top + 8, width: 6, height: axisY - top - 8 }));
    else if (m.kind === "held") g.push(s("rect", { class: "ld-held", x: m.x - 8, y: top + 8, width: 16, height: axisY - top - 8 }));
    else if (m.kind === "cancelled") g.push(s("line", { class: "ld-cx", x1: m.x, x2: m.x, y1: axisY - 18, y2: axisY }), s("line", { class: "ld-cx", x1: m.x - 5, x2: m.x + 5, y1: axisY - 17, y2: axisY - 7 }), s("line", { class: "ld-cx", x1: m.x - 5, x2: m.x + 5, y1: axisY - 7, y2: axisY - 17 }));
    else if (m.kind === "ring") g.push(otherShape(m, axisY));
  }
  // all leader lines first, then the texts with a page-colour halo: a leader that runs behind another label is cut by the halo
  const yOf = (p) => 6 + (Math.max(1, lanes) - 1 - p.lane) * LANE_H + 13;
  for (const p of placed) g.push(s("line", { class: "ld-lead", x1: p.x, x2: p.x, y1: yOf(p) + 3, y2: top + 8 }));
  for (const p of placed) g.push(s("text", { class: `ld-l ${p.cls}`, x: p.left, y: yOf(p) }, p.text));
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
const LEGEND = [["fair", "fair price"], ["band", "give or take"], ["ours", "our order"], ["held", "held back"], ["cancelled", "cancelled"], ["ring seed", "Seed order (Prism\u2019s own)"]];
export function ladderView(row, { auto = false, wide = false, nowMs = Date.now() } = {}) {
  const notes = (row.held ?? []).map((hd) => {
    const why = plainReason({ code: hd.code });
    return why ? h("p", { class: "ld-note" }, `${hd.side ? `${hd.side} ` : ""}held: ${why}`) : null;
  });
  const others = otherMarks(row);
  const has = (side, seed) => others.shown.some((g) => g.side === side && g.seed === seed);
  const legend = [...LEGEND, ...(has("bid", false) ? [["ring", "other traders\u2019 bids (ring)"]] : []), ...(has("ask", false) ? [["diamond", "other traders\u2019 asks (diamond)"]] : []), ...(others.shown.some((g) => g.side === "order" && !g.seed) ? [["square", "other traders\u2019 orders, side unknown (square)"]] : [])];
  const more = others.hiddenN ? h("p", { class: "ld-note" }, `+${others.hiddenN} more orders of other traders (not ours), farther from the fair price (USD ${usdText(others.hiddenUsd)})`) : null;
  return h("div", { class: "ld" },
    h("p", { class: "ld-line small" }, ladderLine(row, auto, nowMs)),
    ...(wide ? [withClass(ladderSvg(row, { auto, wide: true, nowMs }), "ld-wide"), withClass(ladderSvg(row, { auto, nowMs }), "ld-narrow")] : [ladderSvg(row, { auto, nowMs })]),
    notes, more,
    h("ul", { class: "ld-legend" }, legend.map(([k, t]) => h("li", {}, h("span", { class: `sw ${k}` }), t))));
}

// Right-edge labels: keep each one LABEL_GAP below the last (12f S1), then pull the stack back up if it ran past `max`.
const LABEL_GAP = 14;
function spreadLabels(labels, min, max) {
  const out = labels.map((l) => ({ ...l })).sort((a, b) => a.y - b.y);
  out.forEach((l, i) => { l.y = Math.max(l.y, i === 0 ? min : out[i - 1].y + LABEL_GAP); });
  for (let i = out.length - 1; i >= 0; i--) {
    const cap = i === out.length - 1 ? max : out[i + 1].y - LABEL_GAP;
    if (out[i].y > cap) out[i].y = cap;
  }
  return out;
}

// Tiles: consecutive Holds of one code on a market collapse into ONE tile ("HOLD x12"). Quote, Reprice, Pull, Refuse and state records
// always get their own tile; a different code or a different kind splits a run. Returns [{ first, last, n, kind, code }] in order.
export function groupMarkers(points) {
  const out = [];
  for (const p of points) {
    const cur = out[out.length - 1];
    if (p.kind === "hold" && cur && cur.kind === "hold" && cur.code === p.code) { cur.last = p; cur.n += 1; continue; }
    out.push({ first: p, last: p, n: 1, kind: p.kind, code: p.code });
  }
  return out;
}
const tileWord = (t) => `${t.kind === "state" ? "STATE" : kindWord(t.kind)} ${t.n > 1 ? `x${t.n}` : `#${t.last.seq}`}`;
// Colour roles (design 4d): Quote and Reprice blue, Hold neutral, Pull and Refuse accent.
const tileRole = (t) => (t.kind === "state" || ACCENT_KINDS.has(t.kind) ? "hot" : t.kind === "quote" || t.kind === "reprice" ? "blue" : "neutral");

// Timeline of one market (D2): spaced by TIME up to a NOW edge. Word markers per Decision, our orders as labelled lines
// with their age, ghosts of what a Reprice moved and a Pull took away, and a fair price tag at the right edge.
// opts: nowMs (default: the newest point), txUrl (HashScan link of a transaction), live ({bid, ask} from /status).
export function timelineSvg(points, venue, onPick, selSeq = null, opts = {}) {
  const depth = opts.depth ?? null; // ticket 26: GET /live data. Depth bars sit right of the NOW edge; the edge labels move over.
  const W = depth ? 1100 : 1000, L = 44, R = 800, LBL = depth ? 78 : 8;
  const ms = (p) => Date.parse(p.t);
  const times = points.map(ms).filter(Number.isFinite);
  const nowMs = opts.nowMs ?? (times.length ? Math.max(...times) : Date.now());
  const t0 = times.length ? Math.min(...times, nowMs - 60_000) : nowMs - 60_000;
  const span = Math.max(1000, nowMs - t0);
  const x = (t) => L + 8 + ((Math.min(Math.max(t, t0), nowMs) - t0) / span) * (R - L - 8);
  const px = (p) => x(ms(p));
  const orders = orderLines(points, nowMs, opts.live ?? {});

  // marker lanes: a word marker is as wide as its word; overlapping ones stack
  const mk = groupMarkers(points).map((t) => ({ t, p: t.last, w: tileWord(t).length * 7 + 12, cx: px(t.last) }));
  const laneEnd = [];
  for (const m of mk) {
    let lane = laneEnd.findIndex((e) => e <= m.cx - m.w / 2);
    if (lane < 0) { lane = laneEnd.length < 3 ? laneEnd.length : laneEnd.indexOf(Math.min(...laneEnd)); }
    laneEnd[lane] = m.cx + m.w / 2 + 4;
    m.lane = lane;
  }
  const lanes = Math.max(1, laneEnd.length);
  const TOP = 14 + lanes * 22 + 8, H = 96, B = TOP + H, AX = B + 32;

  const vals = [];
  for (const p of points) for (const v of [p.f !== undefined && p.u !== undefined ? p.f + p.u : p.f, p.f !== undefined && p.u !== undefined ? p.f - p.u : p.f, p.b, p.a]) if (typeof v === "number") vals.push(v);
  for (const v of [venue?.venueBid, venue?.venueAsk]) if (typeof v === "number") vals.push(v);
  for (const sd of [orders.bid, orders.ask]) for (const gh of sd.ghosts) vals.push(gh.price);
  const liveFair = typeof depth?.fair?.fair === "number" ? { f: probToCents(depth.fair.fair), u: typeof depth.fair.u === "number" ? probToCents(depth.fair.u) : undefined } : null;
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
    const up = seg.map((p) => `${px(p)},${y(p.f + (p.u ?? 0))}`);
    const dn = seg.map((p) => `${px(p)},${y(p.f - (p.u ?? 0))}`).reverse();
    if (tail) { up.push(`${endX},${y(tail.f + (tail.u ?? 0))}`); dn.unshift(`${endX},${y(tail.f - (tail.u ?? 0))}`); }
    if (up.length > 1) g.push(s("polygon", { points: [...up, ...dn].join(" "), style: "fill:var(--fair-band)" }));
    g.push(s("polyline", { "data-fair": "1", points: [...seg.map((p) => `${px(p)},${y(p.f)}`), ...(tail ? [`${endX},${y(tail.f)}`] : [])].join(" "), fill: "none", "stroke-dasharray": "6 4", "stroke-width": 1.5, style: "stroke:var(--fair)" },
      s("title", {}, fairTitle)));
  });
  for (const p of fPts) g.push(s("circle", { cx: px(p), cy: y(p.f), r: 2.5, style: "fill:var(--fair)" }));
  if (liveFair && !(segs.length && nowMs - ms(fPts[fPts.length - 1]) <= GAP_MS)) {
    g.push(s("circle", { "data-fair-now": "1", cx: endX, cy: y(liveFair.f), r: 3, style: "fill:var(--fair)" }, s("title", {}, "Fair price now, from the agent's status. No record line leads to it.")));
  }

  const edge = [];
  const orderGroup = (name, sd) => {
    const grp = s("g", { "data-order": name });
    for (const seg of sd.segments) {
      grp.append(s("line", { x1: x(seg.from), x2: x(seg.to ?? nowMs), y1: y(seg.price), y2: y(seg.price), "stroke-width": 3, ...(name === "ask" ? { "stroke-dasharray": "8 3" } : {}), style: "stroke:var(--ours)" }));
    }
    if (sd.standing) {
      const st = sd.standing, age = nowMs - st.sinceMs;
      grp.append(s("title", {}, `our ${name} ${cents(st.price)}: standing ${Math.round(age / 60000)} min · repriced ${st.repriced}× · ${opts.mode === "LIVE" ? "HCS" : "record"} #${st.seq}`));
      edge.push({ y: y(st.price) + 4, text: `OUR ${name.toUpperCase()} ${cents(st.price)} · ${ageText(age)}`, style: `fill:${INK};font-weight:600` });
    }
    g.push(grp);
    for (const gh of sd.ghosts) {
      const gx = x(gh.atMs), word = gh.kind === "moved" ? `MOVED ${gh.dir === "up" ? "↑" : "↓"} ${cents(gh.delta)}` : `WITHDRAWN ${cents(gh.price)}`;
      g.push(s("line", { x1: gx, x2: Math.min(R, gx + 70), y1: y(gh.price), y2: y(gh.price), "stroke-dasharray": "3 3", "stroke-width": 2, style: `stroke:${INK2}` }));
      // a ghost at the NOW edge would print over the edge labels: its word then ends at the ghost instead of starting at it
      const nearEdge = gx + 3 + (word.length + (gh.tx && opts.txUrl ? 24 : 0)) * 5.6 > R;
      const label = s("text", { x: nearEdge ? gx - 3 : gx + 3, ...(nearEdge ? { "text-anchor": "end" } : {}), y: y(gh.price) - 4, style: `font-size:10px;fill:${gh.kind === "pulled" ? ACC : INK2}` }, `${word}${gh.tx && opts.txUrl ? " · " : ""}`);
      if (gh.tx && opts.txUrl) label.append(s("a", { href: opts.txUrl(gh.tx), target: "_blank", rel: "noopener" }, "cancelled on Hedera ↗"));
      g.push(label);
    }
  };
  orderGroup("bid", orders.bid);
  orderGroup("ask", orders.ask);
  if (typeof venue?.venueBid === "number") {
    g.push(s("line", { x1: L, x2: R, y1: y(venue.venueBid), y2: y(venue.venueBid), "stroke-width": 1.5, style: `stroke:${INK2}` }));
    edge.push({ y: y(venue.venueBid) + 4, text: `venue best bid ${cents(venue.venueBid)}${venue.seed ? " (seed)" : ""}${venue.stale ? ` as of ${venue.asOf}` : ""}` });
  }
  edge.push({ y: B - 2, text: `venue best ask: ${typeof venue?.venueAsk === "number" ? cents(venue.venueAsk) : "none"}` });
  if (lastF) edge.push({ y: y(lastF.f) + 4, text: `FAIR ${cents(lastF.f)}${lastF.u !== undefined ? ` ±${+Number(lastF.u).toFixed(1)}` : ""}`, style: `fill:${INK};font-weight:700` });
  for (const { y: ly, text, style } of spreadLabels(edge, TOP + 4, B + 8)) g.push(s("text", { x: R + LBL, y: ly, ...(style ? { style } : {}) }, text));

  // venue depth on the side (ticket 26): bids filled, asks outlined, one bar per public level on the price scale
  const book = depth?.book;
  const inScale = (lv) => lv[0] >= lo && lv[0] <= lo + range;
  const shownLv = book ? { bid: (book.bids ?? []).filter(inScale), ask: (book.asks ?? []).filter(inScale) } : null;
  if (shownLv && shownLv.bid.length + shownLv.ask.length > 0) {
    const maxUsd = Math.max(...shownLv.bid.concat(shownLv.ask).map((lv) => lv[1]));
    const grp = s("g", { "data-depth-group": "1" });
    for (const side of ["bid", "ask"]) {
      for (const [c, usd] of shownLv[side]) {
        const w = Math.max(2, (usd / maxUsd) * 64);
        grp.append(s("rect", { "data-depth": side, x: R + 6, y: y(c) - 2.5, width: w, height: 5, class: side === "bid" ? "depth-bid" : "depth-ask" }, s("title", {}, `venue ${side === "bid" ? "bid" : "ask"} ${cents(c)}: USD ${usd}`)));
      }
    }
    g.push(grp);
    const off = (book.bids ?? []).length + (book.asks ?? []).length - shownLv.bid.length - shownLv.ask.length;
    g.push(s("text", { x: R + 6, y: AX + 10, class: "depth-cap" }, `depth: filled bids, outlined asks${off ? ` · ${off} level${off === 1 ? "" : "s"} off the scale` : ""}`));
  }

  // the NOW edge
  g.push(s("line", { "data-now": "1", x1: R, x2: R, y1: TOP - 6, y2: B + 8, "stroke-width": 2, style: `stroke:${INK}` }));

  for (const m of mk) {
    const p = m.p, t = m.t;
    const role = tileRole(t), hot = role === "hot";
    const word = tileWord(t);
    const group = t.n > 1;
    const clock = (q) => utc(q.t);
    const label = group ? `${t.n} holds, ${t.code ?? "no code"}, ${clock(t.first)} to ${clock(t.last)}, newest #${p.seq}` : `${p.kind === "state" ? `state to ${p.to}` : kindWord(p.kind)} #${p.seq}`;
    const sel = selSeq !== null && selSeq >= t.first.seq && selSeq <= t.last.seq;
    const edgeColour = sel ? ACC : hot ? "var(--flap-accent)" : role === "blue" ? "var(--flap-blue)" : "var(--board-edge)";
    const textColour = hot ? "var(--flap-accent)" : role === "blue" ? "var(--flap-blue)" : "var(--flap-ch)";
    const rx = Math.min(Math.max(m.cx - m.w / 2, L), R - m.w), ry = 8 + m.lane * 22;
    const a = s("a", { href: `#receipt=${p.seq}`, "data-tile": String(p.seq), ...(group ? { "data-count": String(t.n) } : {}), "aria-label": label, ...(sel ? { "aria-current": "true" } : {}), style: "cursor:pointer" },
      s("title", {}, group ? label : `${label}${p.code ? `, ${p.code}` : ""}`),
      s("line", { x1: m.cx, x2: m.cx, y1: ry + 18, y2: B, "stroke-dasharray": "2 3", style: `stroke:${INK2};stroke-opacity:0.5` }),
      sel ? s("line", { x1: m.cx, x2: m.cx, y1: ry + 18, y2: B, "stroke-width": 3, style: `stroke:${ACC}` }) : null,
      s("rect", { x: rx, y: ry, width: m.w, height: 18, "stroke-width": sel ? 3 : 1, style: `fill:var(--board);stroke:${edgeColour}` }),
      s("text", { x: rx + m.w / 2, y: ry + 13, "text-anchor": "middle", style: `fill:${textColour};font-weight:700` }, word));
    if (onPick) a.addEventListener("click", () => onPick(p.seq));
    g.push(a);
  }

  // time axis: five ticks spaced by time, then NOW
  for (let i = 0; i < 5; i++) {
    const t = t0 + (span * i) / 5;
    g.push(s("text", { x: x(t), y: AX - 8, "text-anchor": "middle" }, utc(new Date(t).toISOString())));
  }
  g.push(s("text", { x: R, y: AX - 8, "text-anchor": "middle", style: "font-weight:700" }, `NOW ${utc(new Date(nowMs).toISOString())}`));
  g.push(s("line", { x1: L, x2: R, y1: B + 8, y2: B + 8, style: `stroke:${INK}` }));

  // the crosshair (item 2b): lines for the pointer, snapping to our standing orders and the fair price
  const viewH = AX + 34;
  const lines = [["bid", "our bid", orders.bid.standing?.price], ["ask", "our ask", orders.ask.standing?.price], ["fair", "fair", lastF?.f]]
    .filter(([, , price]) => typeof price === "number" && Number.isFinite(price)).map(([id, name, price]) => ({ id, name, price }));
  const geom = { L, R, plotL: L + 8, TOP, B, H, AX, lo, range, t0, span, lines, viewW: W, viewH, xOfMs: x };
  const layer = crosshairLayer(geom);
  g.push(layer.group, layer.readout);
  const svg = s("svg", { viewBox: `0 0 ${W} ${viewH}`, role: "group", tabindex: "0", "aria-label": "Market timeline: fair price with its band, our orders with their age, one marker per decision, spaced by time to now. Arrow keys move between records." }, ...g);
  const marks = marksOf(points, geom, (p) => `${p.kind === "state" ? "STATE" : kindWord(p.kind)} #${p.seq}`);
  wireCrosshair(svg, geom, layer, { marks, selSeq, memo: opts.crosshairMemo ?? null });
  svg.xhGeom = geom;
  return svg;
}
