// Ticket 25 item 1: /board in design order, one why, one pipeline, one ladder, a decision feed with filters.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rec = (k, m, extra = {}) => ({ k, m, ri: "r1", t: "2026-12-05T14:00:00Z", ...extra });
const rows = () => [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: rec("quote", "mA", { f: 40, u: 2, b: 38, a: 42, code: "quote" }) },
  { seq: 3, rec: rec("hold", "mB", { f: 70, u: 3, code: "would_cross", t: "2026-12-05T14:00:05Z" }) },
  { seq: 4, rec: rec("reprice", "mA", { f: 45, u: 2, b: 43, a: 47, tx: "0.0.1@1.2", t: "2026-12-05T14:00:10Z" }), consensus: "1796479213.500000000" },
  { seq: 5, rec: rec("refuse", "mB", { mc: "DIFFERENT", t: "2026-12-05T14:00:20Z" }) },
];
const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:21Z", markets: [
  { market: "mA", title: "Alpha market", best_bid: 400000, best_ask: 500000, fair: 0.45, u: 0.02, our_bid: 430000, our_ask: 470000, foreign: [] },
  { market: "mB", title: "Beta market", best_bid: 600000, best_ask: 700000, fair: 0.7, u: 0.03, foreign: [] },
] };
function ctxFor(want = null) {
  const rs = rows();
  const run = M.splitRun(rs);
  const { selRec } = M.pickRecord(run.decisions, want);
  return { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows: rs }, run, rows: M.boardRows(status, run.decisions),
    selRec, recMissing: false, stale: { stale: false, asOf: null }, baseUrl: "https://x.test/board" };
}
const labelsOf = (el) => { const out = []; walk(el, (n) => { if (n.attrs?.["aria-label"]) out.push(n.attrs["aria-label"]); }); return out; };
const count = (el, pred) => { let k = 0; walk(el, (n) => { if (pred(n)) k++; }); return k; };

test("25-i1: /board sections run in design order", () => {
  const order = labelsOf(V.renderBoard(ctxFor())).filter((l) => ["Markets", "Selected decision", "Market timeline", "Decision ladder", "Decision receipt", "Decision feed"].includes(l));
  assert.deepEqual(order, ["Markets", "Selected decision", "Market timeline", "Decision ladder", "Decision receipt", "Decision feed"]); // design order (D9): the receipt card comes before the feed
});

test("25-i1: one why sentence, one pipeline", () => {
  const el = V.renderBoard(ctxFor(4));
  const c4 = ctxFor(4);
  const why = M.whySentence(c4.selRec.rec, "Alpha market", M.previousDecision(c4.run.decisions, 4, "mA", M.hasPrices)?.rec ?? null);
  // item 7: the decision feed lists the same plain sentence per row, so the sentence can appear again there; the big why line is still ONE
  assert.equal(count(el, (n) => n.className === "why"), 1, "one selected-decision why line");
  let big = null; walk(el, (n) => { if (n.className === "why") big = n; });
  assert.equal(textOf(big), why);
  assert.equal(count(el, (n) => n.className === "pipe"), 1);
});

test("25-i1: D1 the board draws ONE ladder (the selected market); #markets keeps the grid", () => {
  assert.equal(count(V.renderBoard(ctxFor()), (n) => n.className === "ladder"), 1);
  assert.equal(count(V.renderLadders(ctxFor()), (n) => n.className === "ladder"), 2);
});

test("25-i1: the feed lists every market newest first, with HashScan-less PAPER rows and filters", () => {
  const feed = V.renderFeed(ctxFor());
  const seqs = [];
  walk(feed, (n) => { if (n.tag === "tr" && n.attrs?.["data-seq"]) seqs.push(Number(n.attrs["data-seq"])); });
  assert.deepEqual(seqs, [5, 4, 3, 2]);
  const btns = [];
  walk(feed, (n) => { if (n.tag === "button" && n.attrs?.["data-filter"]) btns.push(n.attrs["data-filter"]); });
  assert.deepEqual(btns, ["all", "reprice", "pull", "refuse", "hold", "state"]);
});

test("25-i1: a filter keeps only that kind", () => {
  const seqs = (f) => { const out = []; walk(V.renderFeed(ctxFor(), f), (n) => { if (n.tag === "tr" && n.attrs?.["data-seq"]) out.push(Number(n.attrs["data-seq"])); }); return out; };
  assert.deepEqual(seqs("refuse"), [5]);
  assert.deepEqual(seqs("hold"), [3]);
  assert.deepEqual(seqs("pull"), []);
});

test("25-i1: the timed proof line uses only record facts", () => {
  const steps = M.proofSteps(ctxFor(4).selRec.rec, 4, "1796479213.500000000", "LIVE");
  assert.equal(steps[0].text, "decided 14:00:10 UTC");
  assert.ok(steps.some((s) => s.text === "new bid and ask signed off-chain" || /signed/.test(s.text)));
  assert.ok(steps.some((s) => s.tx === "0.0.1@1.2"));
  const hcs = steps[steps.length - 1];
  assert.match(hcs.text, /^Hedera log \(HCS\) #4/);
  const none = M.proofSteps({ k: "hold", t: "2026-12-05T14:00:10Z" }, 9, undefined);
  assert.equal(none[none.length - 1].text, "PAPER log #9");
});
