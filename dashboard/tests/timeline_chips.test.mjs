// Batch 6, A3: our standing order is a brown filled chip ON its line at the right end ("OUR BID 28c") with an age chip ("6m"), as the design.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, min, kind, extra = {}) => ({ seq, t: new Date(T0 + min * 60_000).toISOString(), kind, ...extra });
const pts = [pt(1, 0, "quote", { f: 33, u: 5, b: 25, a: 31, code: "quote" }), pt(2, 30, "reprice", { f: 33, u: 5, b: 28, a: 31, code: "quote" })];
const NOW = T0 + 36 * 60_000;
const draw = (o = {}, venue = {}) => C.timelineSvg(pts, venue, null, null, { nowMs: NOW, mode: "PAPER", ...o });
const all = (svg, pred) => { const out = []; walk(svg, (n) => { if (pred(n)) out.push(n); }); return out; };
const chipRects = (svg, cls) => all(svg, (n) => n.tag === "rect" && n.attrs.class === cls);

test("A3: OUR BID 28c is a brown chip with a 6m age chip beside it; no edge text for our order", () => {
  const svg = draw();
  const texts = all(svg, (n) => n.tag === "text").map(textOf);
  assert.ok(texts.includes("OUR BID 28c") && texts.includes("6m"), texts.join("|"));
  assert.ok(!texts.some((t) => /^OUR BID .* · /.test(t)), "the old edge text is gone");
  const [chip] = chipRects(svg, "tl-chip tl-chip-ours"), [age] = chipRects(svg, "tl-chip tl-chip-age");
  assert.ok(chip && age);
  assert.ok(Number(chip.attrs.x) + Number(chip.attrs.width) <= Number(age.attrs.x), "the age chip follows the order chip");
});

test("A3: the chip is centred on our bid line and ends inside the plot, left of the NOW edge", () => {
  const bidOnly = [pt(1, 0, "quote", { f: 33, u: 5, b: 25, code: "quote" }), pt(2, 30, "reprice", { f: 33, u: 5, b: 28, code: "quote" })];
  const svg = C.timelineSvg(bidOnly, {}, null, null, { nowMs: NOW, mode: "PAPER" }), g = svg.xhGeom;
  const [chip] = chipRects(svg, "tl-chip tl-chip-ours"), [age] = chipRects(svg, "tl-chip tl-chip-age");
  const yBid = g.TOP + ((g.lo + g.range - 28) / g.range) * g.H;
  assert.ok(Math.abs(Number(chip.attrs.y) + Number(chip.attrs.height) / 2 - yBid) < 0.6);
  assert.ok(Number(age.attrs.x) + Number(age.attrs.width) <= g.R);
});

test("A3: an ask chip does not sit on the bid chip when the two lines are close", () => {
  const svg = draw({}, {});
  const rects = chipRects(svg, "tl-chip tl-chip-ours");
  assert.equal(rects.length, 2);
  const [a, b] = rects.map((r) => ({ y: Number(r.attrs.y), h: Number(r.attrs.height), x: Number(r.attrs.x), w: Number(r.attrs.width) }));
  assert.ok(a.y + a.h <= b.y || b.y + b.h <= a.y, "the chips do not overlap");
});

test("A3: the narrow drawing keeps the edge rows (no room for chips)", () => {
  const texts = all(draw({ narrow: true }), (n) => n.tag === "text").map(textOf);
  assert.ok(texts.includes("OUR BID 28c · 6m"));
});

test("A3: the chip is brown (our order's colour) with dark text; the age chip is outlined", () => {
  assert.match(css, /svg \.tl-chip-ours \{[^}]*fill: var\(--ours\)/);
  assert.match(css, /svg \.tl-chip-age \{[^}]*stroke: var\(--ours\)/);
});

// ---- A4: the venue's best buy offer as a line of purple rings over time, with a dashed SEED BID chip; "OTHER BUYERS" says what the rings are ----
const M = await import("../js/model.mjs");
const seen = (n, price = 64) => Array.from({ length: n }, (_, i) => ({ ms: T0 + (14 + i * 2) * 60_000, price, seed: true }));
const drawV = (o = {}, venue = { venueBid: 64, venueAsk: null, seed: true }) => C.timelineSvg(pts, venue, null, null, { nowMs: NOW, mode: "PAPER", venueSeries: seen(10), ...o });
const yOf = (svg, c) => { const g = svg.xhGeom; return g.TOP + ((g.lo + g.range - c) / g.range) * g.H; };

test("A4: one purple ring per sample this page read, on the best bid's price, in time order", () => {
  const svg = drawV();
  const rings = all(svg, (n) => n.tag === "circle" && /tl-other-ring/.test(n.attrs.class ?? ""));
  assert.equal(rings.length, 10);
  for (const r of rings) assert.ok(Math.abs(Number(r.attrs.cy) - yOf(svg, 64)) < 0.6);
  const xs = rings.map((r) => Number(r.attrs.cx));
  assert.deepEqual(xs, [...xs].sort((a, b) => a - b));
  assert.ok(xs.every((x) => x <= svg.xhGeom.R + 0.1));
  assert.equal(all(svg, (n) => n.tag === "polyline" && /tl-other-line/.test(n.attrs.class ?? "")).length, 1);
});

test("A4: the chip says SEED BID 64c for the Seed's order, BEST BID 64c for another trader's; it is dashed and sits below the rings", () => {
  const svg = drawV();
  const texts = all(svg, (n) => n.tag === "text").map(textOf);
  assert.ok(texts.includes("SEED BID 64c") && texts.includes("OTHER BUYERS"), texts.join("|"));
  const chip = all(svg, (n) => n.tag === "rect" && /tl-seedchip/.test(n.attrs.class ?? ""))[0];
  assert.ok(Number(chip.attrs.y) > yOf(svg, 64) + 4, "below the ring line");
  const other = all(drawV({ venueSeries: seen(10).map((s) => ({ ...s, seed: false })) }, { venueBid: 64, seed: false }), (n) => n.tag === "text").map(textOf);
  assert.ok(other.includes("BEST BID 64c") && !other.includes("SEED BID 64c"));
  assert.match(css, /svg \.tl-seedchip \{[^}]*stroke-dasharray/);
});

test("A4: the old grey venue line and its edge text are gone from the wide drawing (they touched the rings); the narrow rows keep the words", () => {
  assert.ok(!all(drawV(), (n) => n.tag === "text").map(textOf).some((t) => /^Prism best buy offer/.test(t)));
  const narrow = all(drawV({ narrow: true }), (n) => n.tag === "text").map(textOf);
  assert.ok(narrow.some((t) => /^Prism best buy offer: 64c \(Seed\)/.test(t)));
});

test("A4: no ring or chip covers any text", () => {
  const svg = drawV(), g = svg.xhGeom;
  const rings = all(svg, (n) => n.tag === "circle" && /tl-other-ring/.test(n.attrs.class ?? "")).map((r) => ({ x: Number(r.attrs.cx) - 5, y: Number(r.attrs.cy) - 5, w: 10, h: 10 }));
  const chip = all(svg, (n) => n.tag === "rect" && /tl-seedchip/.test(n.attrs.class ?? "")).map((r) => ({ x: Number(r.attrs.x), y: Number(r.attrs.y), w: Number(r.attrs.width), h: Number(r.attrs.height) }));
  const words = all(svg, (n) => n.tag === "text" && !/tl-chip|tl-seedchip|tl-other|tl-span/.test(n.attrs.class ?? "")).map((t) => ({ t: textOf(t), x: Number(t.attrs.x) - (t.attrs["text-anchor"] === "middle" ? textOf(t).length * 3 : 0), y: Number(t.attrs.y) - 10, w: textOf(t).length * 6, h: 12 }))
    .filter((w) => w.x < g.R && w.y > g.TOP - 8 && w.y < g.B);
  for (const w of words) for (const b of [...rings, ...chip]) assert.ok(!(w.x < b.x + b.w && b.x < w.x + w.w && w.y < b.y + b.h && b.y < w.y + w.h), `"${w.t}" is covered`);
});

test("A4: addVenueSample keeps samples at least 5 s apart, newest last, capped; a price of none adds nothing", () => {
  let list = [];
  list = M.addVenueSample(list, { ms: 1000, price: 64, seed: true });
  list = M.addVenueSample(list, { ms: 3000, price: 64, seed: true });
  assert.equal(list.length, 1, "closer than 5 s: not added");
  list = M.addVenueSample(list, { ms: 7000, price: 65, seed: true });
  assert.deepEqual(list.map((x) => x.ms), [1000, 7000]);
  assert.equal(M.addVenueSample(list, { ms: 20000, price: null, seed: false }).length, 2);
  let big = []; for (let i = 0; i < 300; i++) big = M.addVenueSample(big, { ms: i * 6000, price: 50, seed: false });
  assert.equal(big.length, 120);
  assert.equal(big[119].ms, 299 * 6000);
});

test("A4: the board's timeline keeps the best buy offers it read: two polls 10 s apart give two rings, and the note says the book is not kept in the records", async () => {
  const V = await import("../js/views_board.mjs");
  const mk = (min, sec) => ({ k: "quote", ri: "r1", m: "mH", t: new Date(T0 + min * 60_000 + sec * 1000).toISOString(), f: 33, u: 5, b: 28, a: 38, code: "quote" });
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: new Date(T0).toISOString() } }, { seq: 2, rec: mk(1, 0) }];
  const status = { trading_state: "ACTIVE", at: new Date(T0 + 60_000).toISOString(), markets: [{ market: "mH", title: "T", best_bid: 640000, best_ask: null, fair: 0.33, u: 0.05, our_bid: 280000, our_ask: null, foreign: [[640000, 2, true]] }] };
  const run = M.splitRun(rows);
  const ctxAt = (ms) => ({ cfg: { MODE: "PAPER" }, data: { starting: false, status, rows, errors: [] }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], recMissing: false, stale: { stale: false }, baseUrl: "x", nowMs: ms });
  V.renderTimeline(ctxAt(T0 + 2 * 60_000));
  const el = V.renderTimeline(ctxAt(T0 + 2 * 60_000 + 10_000));
  const rings = []; walk(el, (n) => { if (n.tag === "circle" && /tl-other-ring/.test(n.attrs.class ?? "")) rings.push(n); });
  assert.equal(rings.length, 2, "one per poll; the wide drawing draws them (the narrow one lists rows)");
  assert.match(textOf(el), /The purple rings are the best buy offers this page has read since \d\d:\d\d UTC\. The records do not keep the venue's book/);
});

test("A4: samples that fall on one spot are not a smear of rings: rings are at least 14 units apart; the newest is always drawn", () => {
  const dense = Array.from({ length: 200 }, (_, i) => ({ ms: NOW - 200_000 + i * 1000, price: 64, seed: true }));
  const svg = drawV({ venueSeries: dense });
  const xs = all(svg, (n) => n.tag === "circle" && /tl-other-ring/.test(n.attrs.class ?? "")).map((r) => Number(r.attrs.cx));
  assert.ok(xs.length >= 1 && xs.length < 40);
  for (let i = 1; i < xs.length - 1; i++) assert.ok(xs[i] - xs[i - 1] >= 14 - 0.01);
  assert.ok(svg.xhGeom.R - xs[xs.length - 1] < 2, "the newest ring is at the NOW edge");
});

// ---- A5: the fair price is a blue boxed chip at the right edge ----
test("A5: FAIR 33c ± 5c sits in a blue outlined chip at the right edge; the chip holds its text and covers no other text", () => {
  const svg = draw({ depth: { fair: { fair: 0.33, u: 0.05 }, book: { bids: [], asks: [] } } }), W = Number(svg.attrs.viewBox.split(" ")[2]);
  const chip = all(svg, (n) => n.tag === "rect" && n.attrs.class === "tl-fairchip")[0];
  const text = all(svg, (n) => n.tag === "text" && /^FAIR /.test(textOf(n)))[0];
  assert.ok(chip && text && textOf(text) === "FAIR 33c ± 5c");
  const cx = Number(chip.attrs.x), cw = Number(chip.attrs.width), cy = Number(chip.attrs.y), ch = Number(chip.attrs.height);
  assert.ok(Number(text.attrs.x) >= cx && Number(text.attrs.x) + textOf(text).length * 7.2 <= cx + cw + 1 && Number(text.attrs.y) > cy && Number(text.attrs.y) < cy + ch, "the text is inside the chip");
  assert.ok(cx > svg.xhGeom.R && cx + cw <= W, "right of the NOW edge, inside the drawing");
  for (const o of all(svg, (n) => n.tag === "text" && n !== text && Number(n.attrs.x) > svg.xhGeom.R && !/depth-cap/.test(n.attrs.class ?? ""))) assert.ok(Number(o.attrs.y) - 10 >= cy + ch || Number(o.attrs.y) + 2 <= cy, `"${textOf(o)}" meets the fair chip`);
  assert.match(css, /svg \.tl-fairchip \{[^}]*stroke: var\(--fair\)/);
});

test("A4: the OTHER BUYERS word ends clear of the NOW edge; the rings note is shown with the wide drawing only", async () => {
  const svg = drawV(), g = svg.xhGeom;
  const t = all(svg, (n) => n.tag === "text" && textOf(n) === "OTHER BUYERS")[0];
  assert.equal(t.attrs["text-anchor"], "end");
  assert.ok(Number(t.attrs.x) <= g.R - 8, "ends at least 8 units left of the edge");
  const src = readFileSync(new URL("../js/views_board.mjs", import.meta.url), "utf8");
  assert.match(src, /tl-rings-note tl-wide/);
});
