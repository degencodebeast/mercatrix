// Batch 5 A1: the ladder axis zooms to the prices in use (our orders, the fair band, best bid and ask, the Seed), padded and rounded to 5c.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

const NOW = Date.parse("2026-12-05T14:05:00Z");
const decisions = [
  { seq: 3, rec: { k: "hold", m: "mA", t: "2026-12-05T14:02:00Z", rph: "cancel", why: "cancelled bid 25c; rules differ" } },
  { seq: 4, rec: { k: "quote", m: "mA", t: "2026-12-05T14:04:00Z", f: 33, u: 5, b: 28, a: 38, code: "one_sided_would_cross" } },
];
const status = { trading_state: "ACTIVE", markets: [{ market: "mA", title: "T", best_bid: 640000, best_ask: null, fair: 0.33, u: 0.05, our_bid: 280000, our_ask: null,
  foreign: [[640000, 2.1, true], [900000, 3, false], [100000, 2, false]] }] };
const row = () => M.boardRows(status, decisions)[0];
const view = (r, o = {}) => C.ladderView(r, { nowMs: NOW, auto: true, ...o });
const ticks = (el) => { const out = []; walk(el, (n) => { if (n.tag === "text" && n.attrs.class === "ld-tl") out.push(textOf(n)); }); return out; };

test("A1: the range is the prices in use, rounded outwards to 5c with one step of room", () => {
  const [lo, hi] = C.ladderRange(row(), true, NOW);
  assert.equal(lo % 5, 0);
  assert.equal(hi % 5, 0);
  assert.ok(lo <= 25 - 5 && lo > 25 - 10, `lo ${lo} covers the cancelled bid 25c with room`);
  assert.ok(hi >= 64 + 5 && hi < 64 + 10, `hi ${hi} covers the Seed 64c with room`);
});

test("A1: the header states exactly that range", () => {
  const [lo, hi] = C.ladderRange(row(), true, NOW);
  assert.ok(textOf(view(row())).includes(`YES price ${lo}c to ${hi}c`));
});

test("A1: the axis shows a tick every 5c on the wide drawing", () => {
  const [lo, hi] = C.ladderRange(row(), true, NOW);
  const t = ticks(C.ladderSvg(row(), { auto: true, wide: true, nowMs: NOW }));
  assert.deepEqual(t, Array.from({ length: (hi - lo) / 5 + 1 }, (_, i) => `${lo + i * 5}c`));
});

test("A1: a far order of another trader does not stretch the axis; it is counted in the note instead", () => {
  const [lo, hi] = C.ladderRange(row(), true, NOW);
  assert.ok(hi < 90 && lo > 10, "the 90c and 10c orders of other traders are outside");
  const text = textOf(view(row()));
  assert.match(text, /\+2 more orders of other traders \(not ours\)/);
  assert.match(text, /outside this price range/);
});

test("A1: with no price in use the axis stays 0 to 100; best bid and ask count as prices in use", () => {
  assert.deepEqual(C.ladderRange({ foreign: [] }, true, NOW), [0, 100]);
  const [lo, hi] = C.ladderRange({ fair: 50, u: 1, venueBid: 20, venueAsk: 80, hasBook: true, foreign: [] }, true, NOW);
  assert.ok(lo <= 15 && hi >= 85);
});
