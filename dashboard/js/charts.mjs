// SVG ladder (1.4 #1) and timeline (1.4 #2). Drawn from rows built by model.mjs; all text via text nodes.
import { s } from "./dom.mjs";
import { cents, kindWord, ACCENT_KINDS, orderLines, ageText, probToCents } from "./model.mjs";
import { utc } from "./dom.mjs";
import { crosshairLayer, wireCrosshair, marksOf } from "./crosshair.mjs";

const INK = "var(--ink)";
const INK2 = "var(--ink2)";
const ACC = "var(--accent)";
const KIND_LETTER = { quote: "Q", reprice: "R", hold: "H", refuse: "X", pull: "P", take: "T", state: "S" };

// One Decision ladder: vertical 0-100c axis, F dashed, u band shaded, our bid/ask rails, other orders as dots.
export function ladderSvg(row, { auto = false } = {}) {
  const L = 52, R = 340, T = 12, B = 268;
  // auto: the axis fits the prices on show (fair with its band, our orders, other orders), never narrower than 10c
  let lo = 0, hi = 100;
  if (auto) {
    const vals = [];
    if (typeof row.fair === "number") vals.push(row.fair + (row.u ?? 0), row.fair - (row.u ?? 0));
    for (const v of [row.ourBid, row.ourAsk, ...(row.foreign ?? []).map((o) => o.price)]) if (typeof v === "number") vals.push(v);
    if (vals.length) {
      lo = Math.max(0, Math.floor(Math.min(...vals) - 3));
      hi = Math.min(100, Math.ceil(Math.max(...vals) + 3));
      if (hi - lo < 10) { const mid = (hi + lo) / 2; lo = Math.max(0, Math.round(mid - 5)); hi = Math.min(100, lo + 10); lo = Math.max(0, hi - 10); }
    }
  }
  const range = hi - lo;
  const y = (c) => T + ((hi - Math.max(lo, Math.min(hi, c))) / range) * (B - T);
  const g = [];
  const tickStep = range > 40 ? 25 : range > 20 ? 10 : range > 10 ? 5 : 2;
  const ticks = auto ? [] : [0, 25, 50, 75, 100];
  if (auto) for (let t = Math.ceil(lo / tickStep) * tickStep; t <= hi; t += tickStep) ticks.push(t);
  for (const t of ticks) {
    g.push(s("line", { x1: L, x2: R, y1: y(t), y2: y(t), style: `stroke:${INK2};stroke-opacity:0.25` }));
    g.push(s("text", { x: L - 6, y: y(t) + 4, "text-anchor": "end" }, `${t}c`));
  }
  g.push(s("line", { x1: L, x2: L, y1: T, y2: B, style: `stroke:${INK}` }));
  if (row.fair !== null && row.fair !== undefined) {
    const u = row.u ?? 0;
    g.push(s("rect", { x: L, y: y(row.fair + u), width: R - L, height: Math.max(1, y(row.fair - u) - y(row.fair + u)), style: "fill:var(--band)" }));
    g.push(s("line", { x1: L, x2: R, y1: y(row.fair), y2: y(row.fair), "stroke-dasharray": "6 4", "stroke-width": 1.5, style: `stroke:${INK}` }));
    g.push(s("text", { x: R + 6, y: y(row.fair) + 4 }, `F ${cents(row.fair)}`));
    if (u) g.push(s("text", { x: R + 6, y: y(row.fair) + 17 }, `give or take ${cents(u)}`));
  }
  const rail = (c, label, dy) => {
    if (c === null || c === undefined) return;
    g.push(s("line", { x1: L + 20, x2: L + 150, y1: y(c), y2: y(c), "stroke-width": 4, style: `stroke:${INK}` }));
    g.push(s("text", { x: L + 156, y: y(c) + dy, style: `fill:${INK};font-weight:600` }, `${label} ${cents(c)}`));
  };
  rail(row.ourBid, "our bid", 4);
  rail(row.ourAsk, "our ask", 4);
  row.foreign.forEach((o, i) => {
    const cx = L + 200 + (i % 6) * 12;
    g.push(s("circle", { cx, cy: y(o.price), r: 4.5, style: o.seed ? `fill:none;stroke:${INK};stroke-width:1.8` : `fill:${INK2}` },
      s("title", {}, `${o.seed ? "seed order" : "other order"} ${cents(o.price)}, USD ${o.usd}`)));
  });
  if (row.pulled) g.push(s("text", { x: L + 10, y: T + 18, style: `fill:${ACC};font-weight:700;font-size:13px` }, "PULLED: no order"));
  const lastKind = row.last?.rec.k;
  const svg = s("svg", { viewBox: "0 0 500 296", role: "img", "aria-label": `Ladder for ${row.title ?? row.market}: ${lastKind ? kindWord(lastKind) : "no decision yet"}` }, ...g);
  return svg;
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
  const mk = points.map((p) => ({ p, w: `${p.kind === "state" ? "STATE" : kindWord(p.kind)} #${p.seq}`.length * 7 + 12, cx: px(p) }));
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
    if (up.length > 1) g.push(s("polygon", { points: [...up, ...dn].join(" "), style: "fill:var(--band)" }));
    g.push(s("polyline", { "data-fair": "1", points: [...seg.map((p) => `${px(p)},${y(p.f)}`), ...(tail ? [`${endX},${y(tail.f)}`] : [])].join(" "), fill: "none", "stroke-dasharray": "6 4", "stroke-width": 1.5, style: `stroke:${INK}` },
      s("title", {}, fairTitle)));
  });
  for (const p of fPts) g.push(s("circle", { cx: px(p), cy: y(p.f), r: 2.5, style: `fill:${INK}` }));
  if (liveFair && !(segs.length && nowMs - ms(fPts[fPts.length - 1]) <= GAP_MS)) {
    g.push(s("circle", { "data-fair-now": "1", cx: endX, cy: y(liveFair.f), r: 3, style: `fill:${INK}` }, s("title", {}, "Fair price now, from the agent's status. No record line leads to it.")));
  }

  const edge = [];
  const orderGroup = (name, sd) => {
    const grp = s("g", { "data-order": name });
    for (const seg of sd.segments) {
      grp.append(s("line", { x1: x(seg.from), x2: x(seg.to ?? nowMs), y1: y(seg.price), y2: y(seg.price), "stroke-width": 3, ...(name === "ask" ? { "stroke-dasharray": "8 3" } : {}), style: `stroke:${INK}` }));
    }
    if (sd.standing) {
      const st = sd.standing, age = nowMs - st.sinceMs;
      grp.append(s("title", {}, `our ${name} ${cents(st.price)}: standing ${Math.round(age / 60000)} min · repriced ${st.repriced}× · HCS #${st.seq}`));
      edge.push({ y: y(st.price) + 4, text: `OUR ${name.toUpperCase()} ${cents(st.price)} · ${ageText(age)}`, style: `fill:${INK};font-weight:600` });
    }
    g.push(grp);
    for (const gh of sd.ghosts) {
      const gx = x(gh.atMs), word = gh.kind === "moved" ? `MOVED ${gh.dir === "up" ? "↑" : "↓"} ${cents(gh.delta)}` : `WITHDRAWN ${cents(gh.price)}`;
      g.push(s("line", { x1: gx, x2: Math.min(R, gx + 70), y1: y(gh.price), y2: y(gh.price), "stroke-dasharray": "3 3", "stroke-width": 2, style: `stroke:${INK2}` }));
      const label = s("text", { x: gx + 3, y: y(gh.price) - 4, style: `font-size:10px;fill:${gh.kind === "pulled" ? ACC : INK2}` }, `${word}${gh.tx && opts.txUrl ? " · " : ""}`);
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
    const p = m.p;
    const hot = p.kind === "state" ? true : ACCENT_KINDS.has(p.kind); // a Hold is neutral (v3)
    const word = `${p.kind === "state" ? "STATE" : kindWord(p.kind)} #${p.seq}`;
    const label = `${p.kind === "state" ? `state to ${p.to}` : kindWord(p.kind)} #${p.seq}`;
    const sel = p.seq === selSeq;
    const rx = Math.min(Math.max(m.cx - m.w / 2, L), R - m.w), ry = 8 + m.lane * 22;
    const a = s("a", { href: `#receipt=${p.seq}`, "aria-label": label, ...(sel ? { "aria-current": "true" } : {}), style: "cursor:pointer" },
      s("title", {}, `${label}${p.code ? `, ${p.code}` : ""}`),
      s("line", { x1: m.cx, x2: m.cx, y1: ry + 18, y2: B, "stroke-dasharray": "2 3", style: `stroke:${INK2};stroke-opacity:0.5` }),
      sel ? s("line", { x1: m.cx, x2: m.cx, y1: ry + 18, y2: B, "stroke-width": 3, style: `stroke:${ACC}` }) : null,
      s("rect", { x: rx, y: ry, width: m.w, height: 18, "stroke-width": sel ? 3 : 1, style: `fill:var(--board);stroke:${sel ? ACC : hot ? "var(--flap-accent)" : "var(--board-edge)"}` }),
      s("text", { x: rx + m.w / 2, y: ry + 13, "text-anchor": "middle", style: `fill:${hot ? "var(--flap-accent)" : "var(--flap-ch)"};font-weight:700` }, word));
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
