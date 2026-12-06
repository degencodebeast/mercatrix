// Design 4d item 1c: other traders' orders sum per side and price; Seed stays apart; bid and ask differ by shape; a cap with "+N more".
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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
const titles = (el) => { const out = []; walk(el, (n) => { if (n.tag === "title") out.push(textOf(n)); }); return out; };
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
  // M8: another trader's orders carry no label; the sum is in the dot's hover
  assert.ok(!labels(C.ladderView(row(), { auto: true })).some((l) => /3 bids/.test(l)));
  assert.ok(titles(C.ladderView(row(), { auto: false })).includes("other traders: 3 bids at 41c, USD 12"));
});

test("1c: the Seed order is never merged into a non-Seed sum, even at the same price", () => {
  const r = C.otherMarks(row(), 40);
  const at64 = r.shown.filter((g) => g.price === 64);
  assert.equal(at64.length, 2);
  const seed = at64.find((g) => g.seed), other = at64.find((g) => !g.seed);
  assert.equal(seed.usd, 2.1); assert.equal(seed.n, 1);
  assert.equal(other.usd, 7); assert.equal(other.n, 1);
  const l = labels(C.ladderView(row(), { auto: true }));
  assert.ok(l.includes("best bid 64c (Seed)"), "the Seed is the best bid: it carries the one label");
  assert.ok(!l.some((x) => /1 bid 64c/.test(x)), "the other trader's bid at that price has no label");
  const tt = titles(C.ladderView(row(), { auto: true }));
  assert.ok(tt.includes("Seed order (Prism\u2019s own): 1 bid at 64c, USD 2.1") && tt.includes("other traders: 1 bid at 64c, USD 7"), "both in their hovers, never one sum");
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
  const text = textOf(C.ladderView(row(), { auto: false }));
  assert.match(text, new RegExp(`\\+${r.hiddenN} more`));
  const mine = textOf(C.ladderView({ ...row(), foreign: foreign.slice(0, 3) }, { auto: true }));
  assert.ok(!/\+\d+ more/.test(mine), "no +N more when nothing is hidden");
});

test("1c: bids and asks differ by shape, not colour alone; the legend names both", () => {
  let circles = 0, diamonds = 0;
  walk(C.ladderView(row(), { auto: true }), (n) => { if (n.tag === "circle") circles++; if (n.tag === "polygon") diamonds++; });
  assert.ok(circles > 0 && diamonds > 0, `circles ${circles}, diamonds ${diamonds}`);
  const text = textOf(C.ladderView(row(), { auto: true }));
  assert.match(text, /other traders’ bids/); assert.match(text, /other traders’ asks/);
});

test("1c: a side the books cannot name is drawn as a square, labelled 'orders'", () => {
  const r = M.boardRows({ trading_state: "ACTIVE", markets: [{ market: "mA", title: "T", best_bid: null, best_ask: null, fair: 0.5, u: 0.02, foreign: [[500000, 2, false], [500000, 1, false]] }] }, [])[0];
  const g = C.otherMarks(r, 8).shown[0];
  assert.equal(g.side, "order"); assert.equal(g.n, 2); assert.equal(g.usd, 3);
  assert.ok(!labels(C.ladderView(r, { auto: true })).some((l) => /2 orders/.test(l)));
  assert.ok(titles(C.ladderView(r, { auto: true })).includes("other traders: 2 orders at 50c, USD 3"));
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

test("1c review S1: a far Seed is never hidden and never in the hidden count or USD", () => {
  const others = [[400000, 1, false], [410000, 2, false], [420000, 3, false], [430000, 4, false]];
  const far = [[950000, 100, true]];
  const r = { ...row(), foreign: [...others, ...far].map(([p, usd, seed]) => ({ price: p / 10000, usd, seed })), fair: 41, u: 2 };
  const m = C.otherMarks(r, 3);
  assert.ok(m.shown.some((g) => g.seed && g.price === 95), "the Seed stays shown");
  assert.equal(m.hiddenN, 2);
  assert.equal(m.hiddenUsd, 7, "only other traders orders are summed: the two farthest, USD 3 and 4");
  const many = { ...r, foreign: [...[40, 41, 42, 43, 44, 45, 46, 47, 48].map((c) => ({ price: c, usd: 1, seed: false })), { price: 95, usd: 100, seed: true }] };
  const text = textOf(C.ladderView(many, { auto: true }));
  assert.match(text, /\+2 more orders of other traders \(not ours\), farther from the fair price \(USD 2\)/);
  assert.ok(titles(C.ladderView(many, { auto: true })).some((x) => /^Seed order \(Prism\u2019s own\): 1 \w+ at 95c, USD 100$/.test(x)), "the far Seed is still drawn, with its hover");
});

test("1c review N1: our own order at a shared price is not in the sum, and the hidden line says not ours", () => {
  const st = { ...status, markets: [{ ...status.markets[0], our_bid: 410000 }], books: { mA: { bids: [[41, 17]], asks: [] } } }; // the book level counts our USD 5 too
  const r = M.boardRows(st, [])[0];
  const g = C.otherMarks({ ...r, foreign: r.foreign }).shown.find((x) => x.side === "bid" && x.price === 41);
  assert.equal(g.usd, 12, "the ladder sum holds other traders only (the books level says 17 with ours)");
  const text = textOf(C.ladderView(row(), { auto: true }));
  assert.match(text, /not ours/);
});

test("1c review N2: the cancelled mark shows its age from the cancel record's own time and hides after 30 minutes", () => {
  const base = { ...row(), cancelled: { side: "bid", price: 25, seq: 3, t: "2026-12-05T14:00:00Z" }, hasBook: true };
  const at = (min) => labels(C.ladderView(base, { auto: true, nowMs: Date.parse("2026-12-05T14:00:00Z") + min * 60_000 }));
  assert.ok(at(12).includes("bid 25c cancelled 12 min ago"));
  assert.ok(at(0.2).includes("bid 25c cancelled just now"));
  assert.ok(at(29).includes("bid 25c cancelled 29 min ago"));
  assert.ok(!at(31).some((l) => /cancelled/.test(l)), "hidden after 30 minutes");
  const past = M.rowAtRecord(base, { k: "hold", rph: "cancel", why: "cancelled bid 25c", t: "2026-12-05T14:00:00Z" });
  assert.ok(labels(C.ladderView(past, { auto: true, nowMs: Date.parse("2026-12-06T14:00:00Z") })).includes("bid 25c cancelled"), "a past record shows no age and is never hidden");
});

// ---- M8: labels only for our orders, the best bid and ask and the fair chip; everything else is a dot with a hover ----
test("M8: only our orders, the held and cancelled marks, the best bid and the best ask and the FAIR chip carry labels; every other order is a dot", () => {
  const l = labels(C.ladderView(row(), { auto: true }));
  assert.ok(l.every((x) => /^(FAIR |our |best |ask .* held|bid .* held|\d{2}c$|\d+c$|\+|YES)/.test(x) || /cancelled|held/.test(x)), JSON.stringify(l));
  assert.ok(!l.some((x) => /Seed (bid|ask)|^\d+ (bid|ask)s? \d/.test(x)), "no stacked Seed or other-trader labels");
  assert.ok(l.includes("FAIR 55c ± 3c"), l.join("|"));
  assert.ok(!l.some((x) => /give or take/.test(x)), "the band has no floating label: the chip carries it");
  assert.ok(l.some((x) => /^best bid 64c \(Seed\)$/.test(x)) && l.some((x) => /^best ask 66c · USD 8\.4$/.test(x)));
  // dots: one per shown group, each with its hover
  let dots = 0; walk(C.ladderView(row(), { auto: false }), (n) => { if (/ld-ring/.test(n.attrs?.class ?? "")) dots++; });
  assert.ok(dots >= 8, `dots ${dots}`);
  assert.equal(labels(C.ladderView(row(), { auto: true })).filter((x) => /best (bid|ask)/.test(x)).length, 2);
});

test("M8: the FAIR chip is a blue rect behind the text, fair and band on the price scale, and the +N more line stays", () => {
  const svg = C.ladderSvg(row(), { auto: true });
  let chip = null, fairLine = null; walk(svg, (n) => { if (n.attrs?.class === "ld-chip") chip = n; if (n.attrs?.class === "ld-fair") fairLine = n; });
  assert.ok(chip && fairLine);
  assert.ok(textOf(C.ladderView(row(), { auto: true })).includes("more orders of other traders (not ours)"), "the +N more line is kept");
  assert.match(readFileSync(new URL("../style.css", import.meta.url), "utf8"), /svg \.ld-chip \{ fill: var\(--fair\); \}/);
});

test("M8: the best bid and best ask are never hidden by the cap", () => {
  const many = { ...row(), foreign: [...[10, 11, 12, 13, 14, 15, 16, 17, 18, 19].map((c) => ({ price: c, usd: 1, seed: false })), { price: 64, usd: 2, seed: false }, { price: 66, usd: 3, seed: false }], venueBid: 64, venueAsk: 66, fair: 55, u: 3, books: null };
  const m = C.otherMarks(many, 4);
  assert.ok(m.shown.some((g) => g.price === 64) && m.shown.some((g) => g.price === 66));
});
