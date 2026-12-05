// Ticket 23: /board?rec=<seq> deep link, copy link control, and a receipt click that selects that record's time.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const C = await import("../js/charts.mjs");

const rec = (k, m, extra = {}) => ({ k, m, ri: "r1", t: "2026-12-05T14:00:00Z", ...extra });
const rows = (extra = []) => [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: rec("quote", "mA", { f: 40, u: 2, b: 38, a: 42, code: "QUOTE_OK" }) },
  { seq: 3, rec: rec("quote", "mB", { f: 70, u: 3, b: 66, a: 74 }) },
  { seq: 4, rec: rec("reprice", "mA", { f: 45, u: 2, b: 43, a: 47 }) },
  ...extra,
];
function ctxFor(rs, want, baseUrl = "https://x.test/board") {
  const run = M.splitRun(rs);
  const { selRec, missing } = M.pickRecord(run.decisions, want);
  return { cfg: { MODE: "PAPER" }, data: { starting: false, status: null, rows: rs }, run, rows: M.boardRows(null, run.decisions),
    selRec, recMissing: missing, stale: { stale: false, asOf: null }, baseUrl };
}

test("Failing test: parseRec reads a valid seq and ignores a non-number", () => {
  assert.equal(M.parseRec("?rec=4"), 4);
  assert.equal(M.parseRec("?a=1&rec=17"), 17);
  for (const bad of ["", "?", "?rec=", "?rec=abc", "?rec=3abc", "?rec=1.5", "?rec=0", "?rec=-2", "?rec=%", "?rec=1e3"]) assert.equal(M.parseRec(bad), null, bad);
  assert.equal(M.parseRec(undefined), null);
});

test("Failing test: a valid ?rec seq selects that record", () => {
  const ctx = ctxFor(rows(), 3);
  assert.equal(ctx.selRec.seq, 3);
  assert.equal(ctx.recMissing, false);
  assert.equal(textOf(V.renderBoard(ctx)).includes("no such record"), false);
});

test("Failing test: an unknown ?rec seq shows 'no such record' and does not crash", () => {
  const ctx = ctxFor(rows(), 999);
  assert.equal(ctx.recMissing, true);
  let el;
  assert.doesNotThrow(() => { el = V.renderBoard(ctx); });
  assert.ok(textOf(el).includes("no such record"));
  const empty = ctxFor([rows()[0]], 999);
  assert.doesNotThrow(() => V.renderBoard(empty));
});

test("Failing test: a non-number ?rec is ignored and the board opens as usual", () => {
  const want = M.parseRec("?rec=abc");
  const ctx = ctxFor(rows(), want);
  assert.equal(ctx.selRec.seq, 4);
  assert.equal(ctx.recMissing, false);
});

test("Failing test: the receipt has a copy link control that writes the deep link as text", async () => {
  const ctx = ctxFor(rows(), 3);
  let copied = null;
  ctx.copyText = async (t) => { copied = t; };
  const el = V.renderReceipt(ctx);
  let btn = null;
  walk(el, (n) => { if (n.tag === "button" && textOf(n) === "Copy link") btn = n; });
  assert.ok(btn, "a Copy link button");
  await btn.listeners.click();
  assert.equal(copied, "https://x.test/board?rec=3");
});

test("Failing test: the selection survives a poll that adds records", () => {
  assert.equal(ctxFor(rows(), 2).selRec.seq, 2);
  const grown = rows([{ seq: 5, rec: rec("hold", "mA") }, { seq: 6, rec: rec("hold", "mB") }]);
  assert.equal(ctxFor(grown, 2).selRec.seq, 2);
});

test("Failing test: the timeline marks the selected record", () => {
  const pts = M.timelinePoints(M.splitRun(rows()).decisions, [], "mA");
  const svg = C.timelineSvg(pts, null, null, 4);
  const cur = [];
  walk(svg, (n) => { if (n.attrs?.["aria-current"] === "true") cur.push(n.attrs["aria-label"]); });
  assert.equal(cur.length, 1);
  assert.ok(cur[0].includes("#4"));
});

test("Failing test: an older selected record draws its market's ladder at that record's time", () => {
  const ctx = ctxFor(rows(), 2); // seq 2 is the older record of market mA; mA's newest is seq 4
  const text = textOf(V.renderLadders(ctx));
  assert.ok(text.includes("At record #2"), text);
  const rowA = M.rowAtRecord(ctx.rows.find((r) => r.market === "mA"), ctx.selRec.rec);
  assert.equal(rowA.fair, 40);
  assert.equal(rowA.ourBid, 38);
  assert.equal(rowA.ourAsk, 42);
  const newest = textOf(V.renderLadders(ctxFor(rows(), 4)));
  assert.equal(newest.includes("At record"), false);
});
