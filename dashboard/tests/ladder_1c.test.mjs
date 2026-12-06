// Design 4d item 1c: other traders' orders sum per side and price; Seed stays apart; bid and ask differ by shape; a cap with "+N more".
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

// the live BTC shape: ~25 resting orders. [price micros, usd, seed]
const bids = [[640000, 2.1, true], [640000, 7, false], [410000, 5, false], [410000, 3, false], [410000, 4, false], [400000, 1.5, false], [390000, 2, false], [380000, 6.25, false], [350000, 1, false], [300000, 2, false], [250000, 3, false], [200000, 4, false], [150000, 1, false], [100000, 2, false]];
const asks = [[700000, 3, false], [700000, 2, false], [720000, 1, false], [750000, 5, false], [780000, 2, false], [800000, 1, false], [850000, 4, false], [900000, 2.5, false], [950000, 1, false], [990000, 1, false], [660000, 8.4, false]];
const foreign = [...bids, ...asks];
const c = (m) => m / 10000;
const level = (list) => { const o = {}; for (const [p, u] of list) o[c(p)] = Math.round(((o[c(p)] ?? 0) + u) * 100) / 100; return Object.entries(o).map(([k, v]) => [Number(k), v]); };
const status = { trading_state: "ACTIVE", markets: [{ market: "mA", title: "T", best_bid: 640000, best_ask: 660000, fair: 0.55, u: 0.03, foreign }],
  books: { mA: { bids: level(bids).sort((a, b) => b[0] - a[0]), asks: level(asks).sort((a, b) => a[0] - b[0]) } } };
const row = () => M.boardRows(status, [])[0];
const usdOf = (list, price, seed) => Math.round(list.filter((o) => o[0] === price && o[2] === seed).reduce((a, o) => a + o[1], 0) * 100) / 100;
const labels = (el) => { const out = []; walk(el, (n) => { if (n.tag === "text") out.push(textOf(n)); }); return out; };

test("1c: the fixture has about 25 orders", () => assert.equal(foreign.length, 25));

test("1c: other traders' orders at one price and side sum into one mark: count and USD", () => {
  const r = C.otherMarks(row(), 40);
  const m41 = r.shown.find((g) => g.side === "bid" && g.price === 41 && !g.seed);
  assert.equal(m41.n, 3);
  assert.equal(m41.usd, 12);
  const ask70 = r.shown.find((g) => g.side === "ask" && g.price === 70);
  assert.equal(ask70.n, 2); assert.equal(ask70.usd, 5);
  for (const g of r.shown) assert.equal(g.usd, usdOf(foreign, Math.round(g.price * 10000), g.seed), `${g.side} ${g.price}`);
  assert.ok(labels(C.ladderView(row(), { auto: true })).includes("3 bids 41c · USD 12"));
});

test("1c: the Seed order is never merged into a non-Seed sum, even at the same price", () => {
  const r = C.otherMarks(row(), 40);
  const at64 = r.shown.filter((g) => g.price === 64);
  assert.equal(at64.length, 2);
  const seed = at64.find((g) => g.seed), other = at64.find((g) => !g.seed);
  assert.equal(seed.usd, 2.1); assert.equal(seed.n, 1);
  assert.equal(other.usd, 7); assert.equal(other.n, 1);
  const l = labels(C.ladderView(row(), { auto: true }));
  assert.ok(l.includes("Seed bid 64c"));
  assert.ok(l.includes("1 bid 64c · USD 7"));
});

test("1c: the sums agree with the /status books levels (one R129 exposure)", () => {
  const r = C.otherMarks(row(), 40), books = status.books.mA;
  for (const [cents, usd] of books.bids) assert.equal(Math.round(r.shown.filter((g) => g.side === "bid" && g.price === cents).reduce((a, g) => a + g.usd, 0) * 100) / 100, usd, `bid ${cents}`);
  for (const [cents, usd] of books.asks) assert.equal(Math.round(r.shown.filter((g) => g.side === "ask" && g.price === cents).reduce((a, g) => a + g.usd, 0) * 100) / 100, usd, `ask ${cents}`);
});

test("1c: a cap keeps the marks nearest the fair price and says +N more as text", () => {
  const CAP = 8;
  const r = C.otherMarks(row(), CAP);
  assert.ok(r.shown.length <= CAP);
  assert.equal(r.shown.reduce((a, g) => a + g.n, 0) + r.hiddenN, 25);
  const far = Math.min(...r.hiddenDist ?? [Infinity]);
  const near = Math.max(...r.shown.map((g) => Math.abs(g.price - 55)));
  assert.ok(near <= far, "every shown mark is at least as near the fair price as every hidden one");
  const text = textOf(C.ladderView(row(), { auto: true }));
  assert.match(text, new RegExp(`\\+${r.hiddenN} more`));
  const mine = textOf(C.ladderView({ ...row(), foreign: foreign.slice(0, 3) }, { auto: true }));
  assert.ok(!/\+\d+ more/.test(mine), "no +N more when nothing is hidden");
});

test("1c: bids and asks differ by shape, not colour alone; the legend names both", () => {
  let circles = 0, diamonds = 0;
  walk(C.ladderView(row(), { auto: true }), (n) => { if (n.tag === "circle") circles++; if (n.tag === "polygon") diamonds++; });
  assert.ok(circles > 0 && diamonds > 0, `circles ${circles}, diamonds ${diamonds}`);
  const text = textOf(C.ladderView(row(), { auto: true }));
  assert.match(text, /other bids/); assert.match(text, /other asks/);
});

test("1c: a side the books cannot name is drawn as a square, labelled 'orders'", () => {
  const r = M.boardRows({ trading_state: "ACTIVE", markets: [{ market: "mA", title: "T", best_bid: null, best_ask: null, fair: 0.5, u: 0.02, foreign: [[500000, 2, false], [500000, 1, false]] }] }, [])[0];
  const g = C.otherMarks(r, 8).shown[0];
  assert.equal(g.side, "order"); assert.equal(g.n, 2); assert.equal(g.usd, 3);
  assert.ok(labels(C.ladderView(r, { auto: true })).includes("2 orders 50c · USD 3"));
});

test("1c: a Seed dot and another trader's ring at one price are both visible (ring around the dot)", () => {
  const circles = [];
  walk(C.ladderView(row(), { auto: true }), (n) => { if (n.tag === "circle" && n.attrs.cx !== undefined) circles.push(n); });
  const at64 = circles.filter((n) => Math.abs(Number(n.attrs.cx) - Number(circles.find((c) => /seed/.test(c.attrs.class)).attrs.cx)) < 0.01);
  assert.equal(at64.length, 2);
  const seed = at64.find((n) => /seed/.test(n.attrs.class)), ring = at64.find((n) => !/seed/.test(n.attrs.class));
  assert.equal(seed.attrs.cy, ring.attrs.cy);
  assert.ok(Number(ring.attrs.r) - Number(seed.attrs.r) >= 3, "the ring clears the dot by at least 3 units");
});
