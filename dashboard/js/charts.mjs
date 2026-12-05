// SVG ladder (1.4 #1) and timeline (1.4 #2). Drawn from rows built by model.mjs; all text via text nodes.
import { s } from "./dom.mjs";
import { cents, kindWord, ACCENT_KINDS } from "./model.mjs";
import { utc } from "./dom.mjs";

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

// Timeline of one market: F with the u band, our bid and ask as step lines, one marker per Decision and per state.
export function timelineSvg(points, venue, onPick, selSeq = null) {
  const W = 1000, L = 44, R = 800, TOP = 44, H = 62, B = TOP + H, AX = B + 32;
  const n = points.length;
  const x = (i) => (n <= 1 ? (L + R) / 2 : L + (i * (R - L)) / (n - 1));
  const vals = [];
  for (const p of points) for (const v of [p.f !== undefined && p.u !== undefined ? p.f + p.u : p.f, p.f !== undefined && p.u !== undefined ? p.f - p.u : p.f, p.b, p.a]) if (typeof v === "number") vals.push(v);
  for (const v of [venue?.venueBid, venue?.venueAsk]) if (typeof v === "number") vals.push(v);
  const lo = vals.length ? Math.max(0, Math.floor(Math.min(...vals) - 4)) : 0;
  const hi = vals.length ? Math.min(100, Math.ceil(Math.max(...vals) + 4)) : 100;
  const span = Math.max(8, hi - lo);
  const y = (c) => TOP + ((lo + span - c) / span) * H;
  const g = [];
  const step = span > 40 ? 20 : span > 16 ? 10 : 5;
  for (let t = Math.ceil(lo / step) * step; t <= lo + span; t += step) {
    g.push(s("line", { x1: L, x2: R, y1: y(t), y2: y(t), style: `stroke:${INK2};stroke-opacity:0.25` }));
    g.push(s("text", { x: L - 6, y: y(t) + 4, "text-anchor": "end" }, `${t}c`));
  }
  const fPts = points.map((p, i) => ({ i, p })).filter(({ p }) => typeof p.f === "number");
  if (fPts.length) {
    const up = fPts.map(({ i, p }) => `${x(i)},${y(p.f + (p.u ?? 0))}`);
    const dn = fPts.map(({ i, p }) => `${x(i)},${y(p.f - (p.u ?? 0))}`).reverse();
    if (fPts.length > 1) g.push(s("polygon", { points: [...up, ...dn].join(" "), style: "fill:var(--band)" }));
    else g.push(s("rect", { x: x(fPts[0].i) - 6, y: y(fPts[0].p.f + (fPts[0].p.u ?? 0)), width: 12, height: Math.max(1, y(fPts[0].p.f - (fPts[0].p.u ?? 0)) - y(fPts[0].p.f + (fPts[0].p.u ?? 0))), style: "fill:var(--band)" }));
    g.push(s("polyline", { points: fPts.map(({ i, p }) => `${x(i)},${y(p.f)}`).join(" "), fill: "none", "stroke-dasharray": "6 4", "stroke-width": 1.5, style: `stroke:${INK}` }));
    for (const { i, p } of fPts) g.push(s("circle", { cx: x(i), cy: y(p.f), r: 2.5, style: `fill:${INK}` }));
  }
  const edge = [];
  const stepLine = (key, dash) => {
    const pts = points.map((p, i) => ({ i, v: p[key] })).filter((q) => typeof q.v === "number");
    if (!pts.length) return;
    let d = "";
    pts.forEach((q, k) => { d += `${k === 0 ? "M" : "L"}${x(q.i)},${y(pts[k - 1]?.v ?? q.v)} L${x(q.i)},${y(q.v)} `; });
    d += `L${R},${y(pts[pts.length - 1].v)}`;
    g.push(s("path", { d, fill: "none", "stroke-width": 2.5, ...(dash ? { "stroke-dasharray": "2 3" } : {}), style: `stroke:${INK}` }));
    edge.push({ y: y(pts[pts.length - 1].v) + 4, text: `our ${key === "b" ? "bid" : "ask"} ${cents(pts[pts.length - 1].v)}`, style: `fill:${INK};font-weight:600` });
  };
  stepLine("b", false);
  stepLine("a", true);
  if (typeof venue?.venueBid === "number") {
    g.push(s("line", { x1: L, x2: R, y1: y(venue.venueBid), y2: y(venue.venueBid), "stroke-width": 1.5, style: `stroke:${INK2}` }));
    edge.push({ y: y(venue.venueBid) + 4, text: `venue best bid ${cents(venue.venueBid)}${venue.seed ? " (seed)" : ""}${venue.stale ? ` as of ${venue.asOf}` : ""}` });
  }
  edge.push({ y: B - 2, text: `venue best ask: ${typeof venue?.venueAsk === "number" ? cents(venue.venueAsk) : "none"}` });
  for (const { y: ly, text, style } of spreadLabels(edge, TOP + 4, B + 8)) g.push(s("text", { x: R + 8, y: ly, ...(style ? { style } : {}) }, text));
  points.forEach((p, i) => {
    const hot = p.kind === "state" ? true : ACCENT_KINDS.has(p.kind); // a Hold is neutral (v3)
    const label = `${p.kind === "state" ? `state to ${p.to}` : kindWord(p.kind)} #${p.seq}`;
    const sel = p.seq === selSeq;
    const a = s("a", { href: `#receipt=${p.seq}`, "aria-label": label, ...(sel ? { "aria-current": "true" } : {}), style: "cursor:pointer" },
      s("title", {}, `${label}${p.code ? `, ${p.code}` : ""}`),
      s("line", { x1: x(i), x2: x(i), y1: 26, y2: B, "stroke-dasharray": "2 3", style: `stroke:${INK2};stroke-opacity:0.5` }),
      sel ? s("line", { x1: x(i), x2: x(i), y1: 26, y2: B, "stroke-width": 3, style: `stroke:${ACC}` }) : null,
      s("rect", { x: x(i) - 9, y: 8, width: 18, height: 18, "stroke-width": sel ? 3 : 1, style: `fill:var(--board);stroke:${sel ? ACC : hot ? "var(--flap-accent)" : "var(--board-edge)"}` }),
      s("text", { x: x(i), y: 21, "text-anchor": "middle", style: `fill:${hot ? "var(--flap-accent)" : "var(--flap-ch)"};font-weight:700` }, KIND_LETTER[p.kind] ?? "?"));
    if (onPick) a.addEventListener("click", () => onPick(p.seq));
    g.push(a);
  });
  const every = Math.max(1, Math.ceil(n / 10));
  points.forEach((p, i) => {
    if (i % every !== 0 && i !== n - 1) return;
    g.push(s("text", { x: x(i), y: AX - 10, "text-anchor": "middle" }, utc(p.t)));
    g.push(s("text", { x: x(i), y: AX + 3, "text-anchor": "middle", style: "font-size:10px" }, `#${p.seq}`));
  });
  g.push(s("line", { x1: L, x2: R, y1: B + 8, y2: B + 8, style: `stroke:${INK}` }));
  return s("svg", { viewBox: `0 0 ${W} ${AX + 12}`, role: "img", "aria-label": "Market timeline: fair price with its band, our bid and ask, one marker per decision" }, ...g);
}
