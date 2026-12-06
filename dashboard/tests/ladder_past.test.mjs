// M8: a selected older record (a Hold) draws what the records hold: fair and its give or take from the record, our orders from the records that
// show them standing then; it says plainly that the book at that time was not recorded.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rec = (k, extra = {}) => ({ k, m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", ...extra });
const rows = [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: rec("quote", { t: "2026-12-05T14:00:00Z", f: 40, u: 2, b: 38, a: 42, code: "quote" }) },
  { seq: 3, rec: rec("hold", { t: "2026-12-05T14:01:00Z", f: 41, u: 3, code: "would_cross", why: "ask 9.5c would cross" }) },
  { seq: 4, rec: rec("pull", { t: "2026-12-05T14:02:00Z", f: 41, u: 3, code: "stale_reference" }) },
  { seq: 5, rec: rec("hold", { t: "2026-12-05T14:03:00Z", f: 42, u: 3, code: "would_cross" }) },
  { seq: 6, rec: rec("quote", { t: "2026-12-05T14:04:00Z", f: 43, u: 2, b: 40, a: 44, code: "quote" }) },
];
const status = { trading_state: "ACTIVE", at: "2026-12-05T14:04:10Z", markets: [{ market: "mA", title: "T", best_bid: 400000, best_ask: 450000, fair: 0.43, u: 0.02, our_bid: 400000, our_ask: 440000, foreign: [[420000, 3, false]] }] };
const ctxFor = (seq) => { const run = M.splitRun(rows); return { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions.find((d) => d.seq === seq), nowMs: Date.parse("2026-12-05T14:04:20Z") }; };
const ladder = (seq) => V.renderLadder(ctxFor(seq));
const labelsOf = (el) => { const out = []; walk(el, (n) => { if (n.tag === "text") out.push(textOf(n)); }); return out; };

test("M8: a selected Hold shows our orders as the records show them standing then, with the record's fair price", () => {
  const l = labelsOf(ladder(3));
  assert.ok(l.includes("our bid 38c") && l.includes("our ask 42c"), l.join("|"));
  assert.ok(l.includes("fair price 41c, give or take 3c"), "fair and give or take from that record, not today's");
  assert.ok(!l.some((x) => /^best (bid|ask)/.test(x)), "no live book labels on an old record");
});

test("M8: it says plainly that the book at that time was not recorded; no other orders are drawn", () => {
  const t = textOf(ladder(3));
  assert.match(t, /At record #3, 14:01:00 UTC\. The book at that time was not recorded, so no other buyers or sellers are drawn\./);
  assert.match(t, /our orders are the ones the records show standing then/);
  let dots = 0; walk(ladder(3), (n) => { if (/ld-ring/.test(n.attrs?.class ?? "")) dots++; });
  assert.equal(dots, 0);
  assert.ok(!/best buy offer/.test(t), "no live book header");
});

test("M8: after a pull no order of ours is drawn; the newest record shows the live ladder as before", () => {
  const afterPull = labelsOf(ladder(5));
  assert.ok(!afterPull.some((x) => /^our (bid|ask)/.test(x)), afterPull.join("|"));
  assert.ok(!/our orders are the ones/.test(textOf(ladder(5))));
  const live = labelsOf(ladder(6));
  assert.ok(live.includes("our bid 40c") && live.includes("our ask 44c"));
  assert.ok(!/The book at that time/.test(textOf(ladder(6))));
});
