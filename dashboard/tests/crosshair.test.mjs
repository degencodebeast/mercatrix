// Ticket 25 item 2b: the timeline crosshair. Dashed lines that follow the pointer, a time tag (HH:MM:SS UTC) on the bottom axis and a
// price tag (cents) on the side axis, a snap to our bid, our ask or the fair line, a readout in a fixed place, touch (tap, tap) and
// the arrow keys. Every value is read from the scales or from a stored line or record.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, walk, textOf } from "./helpers.mjs";

installFakeDom();
const X = await import("../js/crosshair.mjs");
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const iso = (s) => new Date(T0 + s * 1000).toISOString().replace(".000", "");
const pt = (seq, sec, kind, o = {}) => ({ seq, t: iso(sec), kind, ...o });
const G = { L: 44, R: 800, plotL: 52, TOP: 50, B: 146, H: 96, lo: 20, range: 40, t0: T0, span: 600_000, AX: 178, viewW: 1000, viewH: 212,
  lines: [{ id: "bid", name: "our bid", price: 43 }, { id: "ask", name: "our ask", price: 47 }, { id: "fair", name: "fair", price: 45 }] };

test("25-2b: the time tag comes from the axis scale and the price tag from the y scale at a known pointer position", () => {
  const c = X.crosshairAt({ ...G, lines: [] }, 52 + (800 - 52) / 2, 98); // half way across, half way down
  assert.equal(c.timeLabel, "14:05:00 UTC");
  assert.equal(c.priceLabel, "40c");
  assert.equal(c.snap, null);
  assert.equal(X.crosshairAt({ ...G, lines: [] }, 52, 50).timeLabel, "14:00:00 UTC"); // the left edge is the first tick
  assert.equal(X.crosshairAt({ ...G, lines: [] }, 800, 146).priceLabel, "20c");
});

test("25-2b: outside the plot there is no crosshair", () => {
  for (const [x, y] of [[40, 90], [801, 90], [400, 49], [400, 147], [NaN, 90]]) assert.equal(X.crosshairAt(G, x, y), null, `${x},${y}`);
});

test("25-2b: snap: the nearest line within the snap distance pulls the horizontal line and names itself; beyond it, none", () => {
  const y = (p) => 50 + ((60 - p) / 40) * 96; // 43c -> 90.8, 47c -> 81.2, 45c -> 86
  const near = X.crosshairAt(G, 400, y(43) + 4);
  assert.deepEqual([near.snap.id, near.snap.name, near.priceLabel, near.vy], ["bid", "our bid 43c", "43c", y(43)]);
  assert.equal(X.crosshairAt(G, 400, y(47) - 3).snap.id, "ask");
  const between = X.crosshairAt({ ...G, lines: [G.lines[0], G.lines[1]] }, 400, 84); // ask is 2.8 away, bid 6.8
  assert.equal(between.snap.id, "ask");
  const far = X.crosshairAt({ ...G, lines: [G.lines[0]] }, 400, y(43) + X.SNAP_PX + 2);
  assert.equal(far.snap, null);
  assert.equal(far.vy, y(43) + X.SNAP_PX + 2); // not moved
  assert.equal(X.crosshairAt({ ...G, lines: [G.lines[0]] }, 400, y(43) + X.SNAP_PX).snap.id, "bid"); // exactly at the limit still snaps
});

test("25-2b: keyboard stepping between records: next, previous, stays at the ends, starts from the end it faces", () => {
  const marks = [{ seq: 4, ms: T0 + 540_000, x: 700, price: 45, label: "HOLD #4" }, { seq: 2, ms: T0, x: 60, price: 40, label: "QUOTE #2" }, { seq: 3, ms: T0 + 60_000, x: 100, price: 45, label: "REPRICE #3" }];
  assert.equal(X.stepMark(marks, 2, 1).seq, 3);
  assert.equal(X.stepMark(marks, 3, 1).seq, 4);
  assert.equal(X.stepMark(marks, 3, -1).seq, 2);
  assert.equal(X.stepMark(marks, 4, 1).seq, 4);
  assert.equal(X.stepMark(marks, 2, -1).seq, 2);
  assert.equal(X.stepMark(marks, null, 1).seq, 2);
  assert.equal(X.stepMark(marks, null, -1).seq, 4);
  assert.equal(X.stepMark([], 1, 1), null);
  const m = X.markAt(G, marks[2]);
  assert.equal(m.text, "REPRICE #3 · 14:01:00 UTC · fair 45c");
  assert.equal(X.markAt(G, { seq: 9, ms: T0, x: 60, price: null, label: "HOLD #9" }).vy, null); // no fair price on it: no price line, never a made-up one
});

// --- the drawn chart ---
const pts3 = [pt(2, 0, "quote", { f: 40, u: 2, b: 38, a: 42 }), pt(3, 60, "reprice", { f: 45, u: 2, b: 43, a: 47, tx: "0.0.1@9.9" }), pt(4, 540, "hold", { f: 45, u: 2 }), pt(5, 560, "hold")];
const cls = (n, c) => String(n.attrs?.class ?? "").split(" ").includes(c);
const find = (root, c) => { let hit = null; walk(root, (n) => { if (!hit && cls(n, c)) hit = n; }); return hit; };
const drawn = (extra = {}) => {
  const svg = C.timelineSvg(pts3, { venueBid: 30, venueAsk: 60 }, null, 3, { nowMs: T0 + 600_000, ...extra });
  const g = svg.xhGeom;
  svg.getBoundingClientRect = () => ({ left: 0, top: 0, width: g.viewW, height: g.viewH });
  return { svg, g };
};
const shown = (svg) => find(svg, "xh").attrs.visibility === "visible";

test("25-2b: the chart carries a hidden crosshair layer, a focusable chart and an aria-live readout", () => {
  const { svg, g } = drawn();
  assert.equal(svg.attrs.tabindex, "0");
  assert.equal(shown(svg), false);
  const ro = find(svg, "xh-readout");
  assert.equal(ro.attrs["aria-live"], "polite");
  assert.equal(textOf(ro), "");
  assert.deepEqual(g.lines.map((l) => [l.id, l.price]), [["bid", 43], ["ask", 47], ["fair", 45]]); // the lines are the standing orders and the newest fair price
});

test("25-2b: a mouse over the chart shows the lines and tags with real values; leaving hides them", () => {
  const { svg, g } = drawn();
  svg.listeners.pointermove({ clientX: 426, clientY: 98, pointerType: "mouse" });
  assert.equal(shown(svg), true);

  const c = X.crosshairAt(g, 426, 98);
  assert.equal(textOf(find(svg, "xh-ttext")), c.timeLabel.replace(" UTC", ""));
  assert.equal(textOf(find(svg, "xh-ptext")), c.priceLabel);
  assert.equal(textOf(find(svg, "xh-readout")), c.text);
  svg.listeners.pointerleave({ pointerType: "mouse" });
  assert.equal(shown(svg), false);
  assert.equal(textOf(find(svg, "xh-readout")), "");
});

test("25-2b: near our bid the crosshair snaps, the group takes the line's class and the tag the line's name", () => {
  const { svg, g } = drawn();
  const yBid = g.TOP + ((g.lo + g.range - 43) / g.range) * g.H;
  svg.listeners.pointermove({ clientX: 300, clientY: yBid + 3, pointerType: "mouse" });
  assert.ok(cls(find(svg, "xh"), "snap-bid"));
  assert.equal(textOf(find(svg, "xh-readout")).startsWith("our bid 43c · "), true);
  assert.equal(Number(find(svg, "xh-h").attrs.y1), yBid);
  svg.listeners.pointermove({ clientX: 300, clientY: yBid + 40, pointerType: "mouse" });
  assert.ok(!cls(find(svg, "xh"), "snap-bid"));
});

test("25-2b: the tags and the readout never sit on the right-edge tags or on the axis ticks", () => {
  const { svg, g } = drawn({ depth: { book: { bids: [], asks: [] } } });
  for (const px of [g.plotL, 426, g.R]) { // the extremes included
    svg.listeners.pointermove({ clientX: px, clientY: 98, pointerType: "mouse" });
    const pr = find(svg, "xh-prect"), tr = find(svg, "xh-trect");
    assert.ok(Number(pr.attrs.x) + Number(pr.attrs.width) <= g.L, "price tag stays in the side axis");
    assert.ok(Number(tr.attrs.x) >= g.plotL && Number(tr.attrs.x) + Number(tr.attrs.width) <= g.R, "time tag stays inside the plot width");
  }
  const ro = find(svg, "xh-readout");
  let maxTick = 0, minEdge = Infinity;
  walk(svg, (n) => { if (n.tag === "text" && !cls(n, "xh-readout") && !cls(n, "xh-ptext") && !cls(n, "xh-ttext") && !cls(n, "depth-cap")) { if (Number(n.attrs.x) < g.R) maxTick = Math.max(maxTick, Number(n.attrs.y)); else minEdge = Math.min(minEdge, Number(n.attrs.x)); } });
  assert.ok(Number(ro.attrs.y) > maxTick + 10, "the readout is below the tick labels");
  assert.equal(Number(ro.attrs.x), g.L);
  assert.ok(minEdge >= g.R, "right-edge tags start at the NOW edge; nothing of the crosshair is there");
});

test("25-2b: touch: a tap places the crosshair, a second tap removes it; a mouse move does not move a placed one", () => {
  const { svg } = drawn();
  svg.listeners.pointerdown({ clientX: 426, clientY: 98, pointerType: "touch" });
  assert.equal(shown(svg), true);
  const placed = textOf(find(svg, "xh-readout"));
  svg.listeners.pointermove({ clientX: 200, clientY: 60, pointerType: "mouse" });
  assert.equal(textOf(find(svg, "xh-readout")), placed);
  svg.listeners.pointerdown({ clientX: 100, clientY: 70, pointerType: "touch" });
  assert.equal(shown(svg), false);
});

test("25-2b: keyboard: the arrows move between records and the readout says which; a record without fair price shows no price tag", () => {
  const { svg } = drawn(); // record #3 is the selected one
  svg.listeners.keydown({ key: "ArrowRight", preventDefault() {} });
  assert.equal(textOf(find(svg, "xh-readout")), "HOLD #4 · 14:09:00 UTC · fair 45c");
  assert.equal(shown(svg), true);
  svg.listeners.keydown({ key: "ArrowRight", preventDefault() {} });
  assert.equal(textOf(find(svg, "xh-readout")), "HOLD #5 · 14:09:20 UTC");
  assert.equal(find(svg, "xh-h").attrs.visibility, "hidden");
  svg.listeners.keydown({ key: "ArrowLeft", preventDefault() {} });
  svg.listeners.keydown({ key: "ArrowLeft", preventDefault() {} });
  assert.equal(textOf(find(svg, "xh-readout")), "REPRICE #3 · 14:01:00 UTC · fair 45c");
  svg.listeners.keydown({ key: "Escape" });
  assert.equal(shown(svg), false);
});

test("25-2b: a redraw keeps the crosshair where the pointer is (a live frame swaps the chart)", () => {
  const memo = {};
  const a = drawn({ crosshairMemo: memo });
  a.svg.listeners.pointermove({ clientX: 426, clientY: 98, pointerType: "mouse" });
  const b = drawn({ crosshairMemo: memo });
  assert.equal(shown(b.svg), true);
  b.svg.listeners.pointerleave({ pointerType: "mouse" });
  assert.equal(shown(drawn({ crosshairMemo: memo }).svg), false);
});

test("25-2b: scrolled chart (390 px): the readout and the price tag move with the scroll so they stay in view", () => {
  const { svg, g } = drawn();
  svg.parentNode = { scrollLeft: 100 };
  svg.getBoundingClientRect = () => ({ left: 0, top: 0, width: g.viewW / 2, height: g.viewH / 2 }); // drawn at half size: 100 px of scroll = 200 view-box units
  svg.listeners.pointermove({ clientX: 213, clientY: 49, pointerType: "mouse" });
  assert.equal(Number(find(svg, "xh-readout").attrs.x), g.L + 200);
  assert.equal(Number(find(svg, "xh-ptext").attrs.x), g.L - 8 + 200);
});
