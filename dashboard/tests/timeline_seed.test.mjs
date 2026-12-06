// Item 6 (b): the Seed level mark on the depth bars, from the newest venue_seed record, ONLY on an exact price match.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, min) => ({ seq, t: new Date(T0 + min * 60_000).toISOString(), kind: "hold", code: "venue_seed", f: 50, u: 2 });
const pts = [pt(1, 0), pt(2, 4)];
const depth = { fair: { fair: 0.5, u: 0.02 }, book: { bids: [[52, 3], [20, 1]], asks: [[55, 2]] } };
const draw = (seedPrice, d = depth) => C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 6 * 60_000, mode: "PAPER", depth: d, seedPrice });
const rings = (svg) => { const out = []; walk(svg, (n) => { if (n.attrs?.class === "depth-seed") out.push(n); }); return out; };
const dec = (m, code, why, seq) => ({ seq, rec: { k: "hold", m, code, why, t: "2026-12-05T14:00:00Z" } });

test("seedPriceOf: the newest venue_seed record of the market, parsed from its own text; null otherwise", () => {
  const ds = [dec("mA", "venue_seed", "Seed order 52c vs F 7.5c: never taken; gap 44.5c", 1), dec("mB", "venue_seed", "Seed order 20c vs F 4c: never taken", 2), dec("mA", "venue_seed", "Seed order 52.5c vs F 7.5c: never taken", 3), dec("mA", "would_cross", "x", 4)];
  assert.equal(M.seedPriceOf(ds, "mA"), 52.5, "the newest venue_seed record of that market");
  assert.equal(M.seedPriceOf(ds, "mB"), 20);
  assert.equal(M.seedPriceOf(ds, "mC"), null);
  assert.equal(M.seedPriceOf([dec("mA", "venue_seed", "no price here", 1)], "mA"), null);
});

test("the ring shows on the level with exactly the Seed's price and says it includes the seed order", () => {
  const svg = draw(52);
  const r = rings(svg);
  assert.equal(r.length, 1);
  assert.equal(textOf(r[0].children[0]), "bid 52c: includes the seed order");
  const caps = []; walk(svg, (n) => { if (n.attrs?.class === "depth-cap") caps.push(textOf(n)); });
  const seedCap = []; walk(svg, (n) => { if (/depth-seedcap/.test(n.attrs?.class ?? "")) seedCap.push(textOf(n)); });
  assert.deepEqual(seedCap, ["ring: includes the seed order"], "its own line, so it is not cut at the drawing's edge");
  assert.ok(!/ring:/.test(caps[0]));
});

test("no ring on a near price (52.4c vs a 52c level), with no seed price, or with no depth", () => {
  assert.equal(rings(draw(52.4)).length, 0);
  assert.equal(rings(draw(null)).length, 0);
  assert.equal(rings(draw(undefined)).length, 0);
  assert.equal(rings(C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 6 * 60_000, mode: "PAPER", seedPrice: 52 })).length, 0);
  assert.equal(rings(draw(30)).length, 0, "no level at 30c");
});
