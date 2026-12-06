// Design 4d item 1: one horizontal ladder. Labels come from real record and status fields; none overlap.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

const decisions = [
  { seq: 2, rec: { k: "quote", m: "mA", t: "2026-12-05T14:00:00Z", f: 40, u: 3, b: 25, a: 45 } },
  { seq: 3, rec: { k: "hold", m: "mA", t: "2026-12-05T14:00:30Z", rph: "cancel", why: "cancelled bid 25c; rules differ" } },
  { seq: 4, rec: { k: "quote", m: "mA", t: "2026-12-05T14:01:00Z", f: 40, u: 3, b: 28, a: 9.5, code: "one_sided_would_cross", why: "fair moved; ask held: would_cross" } },
];
const status = { trading_state: "ACTIVE", markets: [{ market: "mA", title: "T", best_bid: 640000, best_ask: null, fair: 0.4, u: 0.03, our_bid: 280000, our_ask: null,
  foreign: [[640000, 2.1, true], [410000, 3, false]] }] };
const rowOf = () => M.boardRows(status, decisions)[0];
const NOW = Date.parse("2026-12-05T14:05:00Z"); // 4 min after the cancel record in the fixture
const view = (row, o) => C.ladderView(row, { nowMs: NOW, ...o });
const labels = (el) => { const out = []; walk(el, (n) => { if (n.tag === "text") out.push(textOf(n)); }); return out; };

test("4d-1: labels read from the record and the live book", () => {
  const el = view(rowOf(), { auto: true });
  const all = labels(el);
  for (const want of ["our bid 28c", "ask 9.5c held", "bid 25c cancelled 4 min ago", "Seed bid 64c", "fair 40c", "give or take 3c"]) assert.ok(all.includes(want), `${want} in ${JSON.stringify(all)}`);
  const text = textOf(el);
  assert.match(text, /YES price \d+c to \d+c · best buy offer 64c \(Seed\) · no sell offers/);
  assert.ok(text.includes(M.plainReason({ code: "would_cross" })), "hold reason from the existing why template");
});

test("4d-1: a legend names the marks", () => {
  const text = textOf(view(rowOf(), { auto: true }));
  for (const w of ["fair price", "give or take", "our order", "held back", "cancelled", "Seed order (Prism\u2019s own)"]) assert.ok(text.includes(w), w);
});

test("4d-1: a market with no orders and no book shows no invented mark or line", () => {
  const row = M.boardRows({ trading_state: "ACTIVE", markets: [{ market: "mB", title: "B", best_bid: null, best_ask: null, fair: 0.5, u: null, foreign: [] }] }, [])[0];
  const text = textOf(view(row, { auto: true }));
  for (const bad of ["our bid", "our ask", "Seed bid", "HBAR", "Seed order 64c", "Now:"]) assert.ok(!text.includes(bad), bad);
  assert.ok(!labels(view(row, { auto: true })).some((l) => /cancelled|held/.test(l)));
  assert.match(text, /no buy offers · no sell offers/);
  assert.ok(!labels(view(row, { auto: true })).some((l) => /bid|ask|Seed/.test(l)));
});

test("4d-1: a held side with no recorded price gets a note, never a mark", () => {
  const d = [{ seq: 1, rec: { k: "quote", m: "mA", f: 40, u: 3, b: 28, code: "one_sided_would_cross", why: "x; ask held: would_cross" } }];
  const el = view(M.boardRows(status, d)[0], { auto: true });
  assert.ok(!labels(el).some((l) => /held$/.test(l)));
  assert.match(textOf(el), /ask held: Our price would cross/);
});

test("4d-1: a past record draws no live book", () => {
  const past = M.rowAtRecord(rowOf(), decisions[2].rec);
  const text = textOf(view(past, { auto: true }));
  assert.ok(!/best buy offer/.test(text));
  assert.ok(!labels(view(past, { auto: true })).some((l) => /Seed/.test(l)));
});

test("4d-1: aria-label summary on the svg, text nodes only", () => {
  let svg = null;
  walk(view(rowOf(), { auto: true }), (n) => { if (n.tag === "svg") svg = n; });
  assert.match(svg.attrs["aria-label"], /^Ladder for T: QUOTE/);
  assert.equal(svg.attrs.role, "img");
});

test("4d-1: label layout is pure: no two label ranges in one lane intersect, all inside the width", () => {
  const items = [4, 6, 8, 10, 12, 100, 101, 460, 470, 479].map((x, i) => ({ id: i, x, text: `label number ${i}` }));
  const { placed, lanes } = C.layoutLabels(items, { width: 480, charW: 8.2, gap: 8 });
  assert.equal(placed.length, items.length);
  assert.ok(lanes >= 2);
  for (const p of placed) assert.ok(p.left >= 0 && p.right <= 480, `${p.text} inside`);
  for (const a of placed) for (const b of placed) if (a !== b && a.lane === b.lane) assert.ok(a.right + 8 <= b.left || b.right + 8 <= a.left, `${a.text} vs ${b.text}`);
});

test("4d-1: one label that fits takes lane 0", () => {
  const { placed, lanes } = C.layoutLabels([{ id: 1, x: 200, text: "fair 40c" }], { width: 480, charW: 8.2, gap: 8 });
  assert.equal(lanes, 1);
  assert.equal(placed[0].lane, 0);
});

test("4d-1b: layout holds at 1100 and 360 wide: no label overlap, nothing outside", () => {
  for (const width of [1100, 480, 360]) {
    const xs = [5, 20, 22, 24, 40, 41, 300, 302, 600, 1090, 358, 359].filter((x) => x <= width);
    const items = xs.map((x, i) => ({ id: i, x, text: i % 2 ? "give or take 3c" : "our bid 28c" }));
    const { placed } = C.layoutLabels(items, { width, charW: 8.2, gap: 8 });
    for (const p of placed) assert.ok(p.left >= 0 && p.right <= width, `${width}: ${p.text} inside`);
    for (const a of placed) for (const b of placed) {
      if (a === b) continue;
      if (a.lane === b.lane) assert.ok(a.right + 8 <= b.left || b.right + 8 <= a.left, `${width}: overlap`);
    }
  }
});

test("4d-1b: the board ladder carries a wide and a narrow drawing; the wide one spans 1100 units", () => {
  const svgs = [];
  walk(view(rowOf(), { auto: true, wide: true }), (n) => { if (n.tag === "svg") svgs.push(n); });
  assert.deepEqual(svgs.map((n) => n.attrs.class).sort(), ["ld-narrow", "ld-wide"]);
  assert.match(svgs.find((n) => n.attrs.class === "ld-wide").attrs.viewBox, /^0 0 1100 /);
});
