// Item 6 (b), as fixed: the Seed ring on the depth bars uses the LIVE Seed orders of the newest /status (foreign entries flagged seed), a level
// matching on price AND side. The old rule (the newest venue_seed record's text, at any age, on any level of that price) is gone.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, min) => ({ seq, t: new Date(T0 + min * 60_000).toISOString(), kind: "hold", code: "venue_seed", f: 50, u: 2 });
const pts = [pt(1, 0), pt(2, 4)];
const depth = (bids, asks) => ({ fair: { fair: 0.5, u: 0.02 }, book: { bids, asks } });
const draw = (seedLevels, d = depth([[52, 3], [20, 1]], [[55, 2]])) => C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 6 * 60_000, mode: "PAPER", depth: d, seedLevels });
const rings = (svg) => { const out = []; walk(svg, (n) => { if (n.attrs?.class === "depth-seed") out.push(n); }); return out; };
// a market row as boardRows builds it from /status: foreign [price in cents, usd, seed], books for the side
const rowOf = (foreign, books = { bids: [[52, 3]], asks: [[55, 2]] }) => ({ market: "mA", foreign: foreign.map(([price, usd, seed]) => ({ price, usd, seed })), books, venueBid: null, venueAsk: null });

test("the model no longer reads the Seed price from a record's text", () => {
  assert.equal(M.seedPriceOf, undefined);
});

test("seedLevelsOf: the live Seed orders with their side from the books; other traders' orders and unplaceable sides give none", () => {
  assert.deepEqual(C.seedLevelsOf(rowOf([[52, 2, true], [55, 1, false]])), [{ side: "bid", price: 52 }]);
  assert.deepEqual(C.seedLevelsOf(rowOf([[55, 2, true]])), [{ side: "ask", price: 55 }]);
  assert.deepEqual(C.seedLevelsOf(rowOf([[52, 2, true]], { bids: [[52, 3]], asks: [[52, 2]] })), [], "a price at both sides' levels: the side is unknown, so no ring");
  assert.deepEqual(C.seedLevelsOf(rowOf([[40, 2, true]], null)), [], "no books and no best prices: no side");
  assert.deepEqual(C.seedLevelsOf(null), []);
});

test("a live Seed order rings the level of its price AND side, and says it includes the seed order", () => {
  const svg = draw([{ side: "bid", price: 52 }]);
  const r = rings(svg);
  assert.equal(r.length, 1);
  assert.equal(textOf(r[0].children[0]), "bid 52c: includes the seed order");
  const seedCap = []; walk(svg, (n) => { if (/depth-seedcap/.test(n.attrs?.class ?? "")) seedCap.push(textOf(n)); });
  assert.deepEqual(seedCap, ["ring: includes the seed order"]);
});

test("an old venue_seed record plus another trader's level at that price: no ring (no live Seed order, so no seedLevels)", () => {
  assert.equal(rings(draw([])).length, 0);
  assert.equal(rings(draw(undefined)).length, 0);
  assert.equal(rings(draw(null)).length, 0);
});

test("a bid and an ask at the same price: ONE ring, on the Seed's side", () => {
  const both = depth([[52, 3]], [[52, 2]]);
  const onBid = rings(draw([{ side: "bid", price: 52 }], both));
  assert.equal(onBid.length, 1);
  assert.match(textOf(onBid[0].children[0]), /^bid 52c/);
  const onAsk = rings(draw([{ side: "ask", price: 52 }], both));
  assert.equal(onAsk.length, 1);
  assert.match(textOf(onAsk[0].children[0]), /^ask 52c/);
});

test("no ring on a near price, a price with no level, or with no depth data", () => {
  assert.equal(rings(draw([{ side: "bid", price: 52.4 }])).length, 0);
  assert.equal(rings(draw([{ side: "bid", price: 30 }])).length, 0);
  assert.equal(rings(C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 6 * 60_000, mode: "PAPER", seedLevels: [{ side: "bid", price: 52 }] })).length, 0);
});
