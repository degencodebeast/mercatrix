// Timeline crosshair (ticket 25 item 2b). Pure maths first (crosshairAt, markAt, stepMark), then the SVG layer and its wiring.
// Every label is a real value: the time from the axis scale, the price from the y scale or from the snapped line, a record's own fields.
import { s, utc } from "./dom.mjs";
import { cents } from "./model.mjs";

export const SNAP_PX = 10; // view-box units: a line within this many units of the pointer pulls the crosshair onto it
const PRICE_TAG_W = 42;
const TIME_TAG_W = 74;

const hhmmss = (ms) => `${utc(new Date(ms).toISOString())} UTC`;
const yOf = (g, price) => g.TOP + ((g.lo + g.range - price) / g.range) * g.H;
export const priceAtY = (g, vy) => g.lo + g.range - ((vy - g.TOP) / g.H) * g.range;
export const timeAtX = (g, vx) => g.t0 + ((vx - g.plotL) / (g.R - g.plotL)) * g.span;

// The crosshair for a pointer at view-box (vx, vy). null when the pointer is outside the plot.
// g.lines: [{ id, name, price }] (our bid, our ask, fair): the nearest one within SNAP_PX wins.
export function crosshairAt(g, vx, vy) {
  if (![vx, vy].every(Number.isFinite) || vx < g.plotL || vx > g.R || vy < g.TOP || vy > g.B) return null;
  const tMs = timeAtX(g, vx);
  let best = null;
  for (const ln of g.lines) {
    const d = Math.abs(yOf(g, ln.price) - vy);
    if (d <= SNAP_PX && (best === null || d < best.d)) best = { ln, d };
  }
  const price = best ? best.ln.price : priceAtY(g, vy);
  const timeLabel = hhmmss(tMs);
  const snap = best ? { id: best.ln.id, name: `${best.ln.name} ${cents(best.ln.price)}` } : null;
  return { vx, vy: best ? yOf(g, best.ln.price) : vy, timeLabel, priceLabel: cents(Math.round(price * 10) / 10), snap,
    text: snap ? `${snap.name} · ${timeLabel}` : `${cents(Math.round(price * 10) / 10)} · ${timeLabel}` };
}

// The crosshair for one record (keyboard). The price line shows only if the record carries a fair price.
export function markAt(g, mark) {
  const has = typeof mark.price === "number" && Number.isFinite(mark.price);
  const timeLabel = hhmmss(mark.ms);
  return { vx: mark.x, vy: has ? yOf(g, mark.price) : null, timeLabel, priceLabel: has ? cents(mark.price) : null, snap: null, seq: mark.seq,
    text: `${mark.label} · ${timeLabel}${has ? ` · fair ${cents(mark.price)}` : ""}` };
}

// The next (dir 1) or previous (dir -1) record by time; at an end it stays. No current record: the newest for left, the oldest for right.
export function stepMark(marks, seq, dir) {
  const m = [...marks].sort((a, b) => a.ms - b.ms || a.seq - b.seq);
  if (!m.length) return null;
  const i = m.findIndex((x) => x.seq === seq);
  if (i < 0) return dir > 0 ? m[0] : m[m.length - 1];
  return m[Math.min(m.length - 1, Math.max(0, i + dir))];
}

export function marksOf(points, g, labelOf) {
  return points.map((p) => ({ seq: p.seq, ms: Date.parse(p.t), x: g.xOfMs(Date.parse(p.t)), price: typeof p.f === "number" ? p.f : null, label: labelOf(p) }))
    .filter((m) => Number.isFinite(m.ms));
}

// The drawn layer: two dashed lines, two axis tags, one readout line in a FIXED place (bottom left, under the time axis).
// `mirror` (optional): called with the readout text on every show and with "" on hide, so the page can print the reading in the title row.
export function crosshairLayer(g, mirror = null) {
  const vline = s("line", { class: "xh-line xh-v", y1: g.TOP - 6, y2: g.B + 8 });
  const hline = s("line", { class: "xh-line xh-h", x1: g.L, x2: g.R });
  const pData = document.createTextNode(""), tData = document.createTextNode(""), rData = document.createTextNode("");
  const ptext = s("text", { class: "xh-ptext", "text-anchor": "end" }, pData);
  const prect = s("rect", { class: "xh-prect", width: PRICE_TAG_W, height: 16, x: g.L - 4 - PRICE_TAG_W });
  const ttext = s("text", { class: "xh-ttext", "text-anchor": "middle" }, tData);
  const trect = s("rect", { class: "xh-trect", width: TIME_TAG_W, height: 16 });
  const readout = s("text", { class: "xh-readout", x: g.L, y: g.AX + 26, role: "status", "aria-live": "polite" }, rData);
  const grp = s("g", { class: "xh", visibility: "hidden", "pointer-events": "none" }, vline, hline, prect, ptext, trect, ttext);
  const tagsOk = (on) => { for (const n of [hline, prect, ptext]) n.setAttribute("visibility", on ? "visible" : "hidden"); };
  const set = (n, k, v) => n.setAttribute(k, String(v));
  const show = (c, off = 0) => { // off: view-box units the chart is scrolled by (390 px), so the side tag and the readout stay in view
    set(grp, "visibility", "visible");
    grp.setAttribute("class", `xh${c.snap ? ` snap-${c.snap.id}` : ""}`);
    set(vline, "x1", c.vx); set(vline, "x2", c.vx);
    const tx = Math.min(g.R - TIME_TAG_W / 2, Math.max(g.plotL + TIME_TAG_W / 2, c.vx)); // the time tag stays inside the plot width
    set(trect, "x", tx - TIME_TAG_W / 2); set(trect, "y", g.AX - 2); set(ttext, "x", tx); set(ttext, "y", g.AX + 10);
    tData.data = c.timeLabel.replace(" UTC", "");
    if (c.vy === null || c.priceLabel === null) tagsOk(false);
    else {
      tagsOk(true);
      set(hline, "y1", c.vy); set(hline, "y2", c.vy);
      set(prect, "x", g.L - 4 - PRICE_TAG_W + off); set(prect, "y", c.vy - 8); set(ptext, "x", g.L - 8 + off); set(ptext, "y", c.vy + 4);
      pData.data = c.priceLabel;
    }
    set(readout, "x", g.L + off);
    rData.data = c.text;
    mirror?.(c.text);
  };
  const hide = () => { set(grp, "visibility", "hidden"); rData.data = ""; mirror?.(""); };
  return { group: grp, readout, show, hide };
}

// Wire the pointer, touch and keyboard to one svg. `memo` keeps the crosshair across a redraw of the same chart (a live frame).
export function wireCrosshair(svg, g, layer, { marks, selSeq = null, memo = null } = {}) {
  let placed = false; // touch: a tap places the crosshair, a second tap removes it
  let curSeq = selSeq;
  const view = (e) => {
    const r = svg.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? { vx: ((e.clientX - r.left) / r.width) * g.viewW, vy: ((e.clientY - r.top) / r.height) * g.viewH } : { vx: NaN, vy: NaN };
  };
  const scrolled = () => { const r = svg.getBoundingClientRect?.() ?? { width: 0 }; return r.width > 0 ? (svg.parentNode?.scrollLeft ?? 0) * (g.viewW / r.width) : 0; };
  const place = (vx, vy) => {
    const c = crosshairAt(g, vx, vy);
    if (!c) { layer.hide(); if (memo) memo.pos = null; return false; }
    layer.show(c, scrolled()); curSeq = null; if (memo) memo.pos = { vx, vy };
    return true;
  };
  const clear = () => { layer.hide(); placed = false; if (memo) memo.pos = null; };
  svg.addEventListener("pointermove", (e) => { if (e.pointerType !== "touch" && !placed) { const p = view(e); place(p.vx, p.vy); } });
  svg.addEventListener("pointerleave", (e) => { if (e.pointerType !== "touch" && !placed) clear(); });
  svg.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "touch") return;
    if (placed) { clear(); return; }
    const p = view(e);
    placed = place(p.vx, p.vy);
  });
  svg.addEventListener("keydown", (e) => {
    const dir = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (e.key === "Escape") { clear(); return; }
    if (e.key === "Enter" && curSeq !== null && globalThis.location) { globalThis.location.hash = `#receipt=${curSeq}`; return; }
    if (!dir) return;
    e.preventDefault?.();
    const m = stepMark(marks, curSeq, dir);
    if (!m) return;
    curSeq = m.seq; placed = false;
    layer.show(markAt(g, m), scrolled());
  });
  svg.addEventListener("blur", () => { if (curSeq !== null) layer.hide(); });
  if (memo?.pos) place(memo.pos.vx, memo.pos.vy);
}

