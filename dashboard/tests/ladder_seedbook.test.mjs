// The real LIVE case: the Seed account holds about 25 orders from 1c to 97c. The axis zooms to the prices in use only, and only the few named marks carry text.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

const NOW = Date.parse("2026-12-05T14:05:00Z");
const seedBids = [1, 5, 10, 15, 20, 25, 28, 31, 34, 36, 38, 40, 42].map((c) => [c * 10000, 5, true]);
const seedAsks = [50, 55, 60, 64, 71, 78, 84, 90, 94, 97, 45, 47].map((c) => [c * 10000, 5, true]);
const foreign = [...seedBids, ...seedAsks];
const level = (list) => Object.entries(list.reduce((o, [p, u]) => ({ ...o, [p / 10000]: (o[p / 10000] ?? 0) + u }), {})).map(([k, v]) => [Number(k), v]);
const status = { trading_state: "ACTIVE", markets: [{ market: "mH", title: "T", best_bid: 420000, best_ask: 450000, fair: 0.33, u: 0.05, our_bid: 280000, our_ask: null, foreign }],
  books: { mH: { bids: level(seedBids).sort((a, b) => b[0] - a[0]), asks: level(seedAsks).sort((a, b) => a[0] - b[0]) } } };
const decisions = [{ seq: 4, rec: { k: "quote", ri: "r1", m: "mH", t: "2026-12-05T14:04:00Z", f: 33, u: 5, b: 28, a: 38, code: "one_sided_would_cross", why: "fair moved; ask held: would_cross" } }];
const row = () => M.boardRows(status, decisions)[0];
const texts = (el) => { const out = []; walk(el, (n) => { if (n.tag === "text" && /ld-l/.test(n.attrs.class ?? "")) out.push(textOf(n)); }); return out; };
const rings = (el) => { let n = 0; walk(el, (x) => { if (/ld-ring/.test(x.attrs?.class ?? "")) n++; }); return n; };

test("the fixture has 25 Seed levels from 1c to 97c", () => {
  assert.equal(foreign.length, 25);
  assert.equal(Math.min(...foreign.map((o) => o[0])) / 10000, 1);
  assert.equal(Math.max(...foreign.map((o) => o[0])) / 10000, 97);
});

test("the zoom ignores the Seed levels that are not the best bid or best ask", () => {
  const [lo, hi] = C.ladderRange(row(), true, NOW);
  assert.ok(hi - lo < 60, `range ${lo} to ${hi} must not follow the Seed book`);
  assert.ok(lo > 1 && hi < 97);
  assert.ok(lo <= 20 && hi >= 50, "it still covers the fair band, our order, the held ask and the best bid and ask");
});

test("the zoom does not move when a far Seed level is added or taken away", () => {
  const far = { ...row(), foreign: row().foreign.filter((o) => o.price > 3 && o.price < 95) };
  assert.deepEqual(C.ladderRange(far, true, NOW), C.ladderRange(row(), true, NOW));
});

test("the label count stays small with 25 Seed levels: ours, best bid, best ask, fair, held, cancelled only", () => {
  const t = texts(C.ladderSvg(row(), { auto: true, wide: true, nowMs: NOW }));
  assert.ok(t.length <= 6, JSON.stringify(t));
  assert.ok(!t.some((x) => /^Seed /.test(x) && !/42c|45c/.test(x)), "no label on the other Seed orders");
  for (const want of ["our bid 28c", "fair price 33c, give or take 5c", "Seed bid 42c", "Seed ask 45c"]) assert.ok(t.includes(want), `${want} in ${JSON.stringify(t)}`);
});

test("every other Seed order is still a ring on the axis, and the ones off the axis are counted in the note", () => {
  const el = C.ladderView(row(), { auto: true, wide: true, nowMs: NOW });
  const [lo, hi] = C.ladderRange(row(), true, NOW);
  const inside = foreign.filter(([p]) => p / 10000 >= lo && p / 10000 <= hi).length;
  assert.equal(rings(C.ladderSvg(row(), { auto: true, wide: true, nowMs: NOW })), inside);
  assert.match(textOf(el), new RegExp(`\\+${foreign.length - inside} more Seed orders \\(Prism.s own\\), outside this price range`));
});

test("a Seed ring on the axis never touches a tick label: the labels sit below the ring", () => {
  const svg = C.ladderSvg(row(), { auto: true, wide: true, nowMs: NOW });
  const axisY = Number(((() => { let a; walk(svg, (n) => { if (n.attrs?.class === "ld-axis") a = n; }); return a; })()).attrs.y1);
  const r = Number((() => { let c; walk(svg, (n) => { if (n.tag === "circle" && /seed/.test(n.attrs.class ?? "")) c = n; }); return c; })().attrs.r) + 2; // radius plus half the stroke
  walk(svg, (n) => { if (n.tag === "text" && n.attrs.class === "ld-tl") assert.ok(Number(n.attrs.y) - 9 >= axisY + r, `tick label at ${n.attrs.y} meets the ring (bottom ${axisY + r})`); });
});
