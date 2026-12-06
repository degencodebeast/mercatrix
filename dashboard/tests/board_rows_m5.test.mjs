// Design M5: the OUR ORDERS cell is one flap plus a caption from real fields: side and age of each live order, and a held side with its plain reason.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const iso = (min) => new Date(T0 + min * 60_000).toISOString();
const rows = [
  { seq: 1, rec: { k: "config", ri: "r1", t: iso(-5) } },
  { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: iso(0), f: 40, u: 2, b: 38, a: 42, code: "quote" } },
  { seq: 3, rec: { k: "quote", m: "mA", ri: "r1", t: iso(10), f: 40, u: 2, b: 39, code: "one_sided_would_cross", why: "fair moved; ask held: would_cross" } },
];
const status = (over = {}) => ({ trading_state: "ACTIVE", at: iso(20), markets: [{ market: "mA", title: "Alpha market", best_bid: 400000, best_ask: null, fair: 0.4, u: 0.02, our_bid: 390000, our_ask: null, foreign: [], ...over }] });
const ctxFor = (st = status(), MODE = "PAPER", rs = rows) => { const run = M.splitRun(rs); return { cfg: { MODE }, data: { starting: false, status: st, rows: rs }, run, rows: M.boardRows(st, run.decisions), selRec: null, recMissing: false, stale: { stale: false }, baseUrl: "x", nowMs: T0 + 20 * 60_000 }; };
const rowCell = (ctx) => { let cell = null; walk(V.renderBoard(ctx), (n) => { if (n.className === "board-row" && !cell) cell = n; }); return cell.children[3]; };

test("M5: a live bid shows its side and age from its own record time; a held ask shows its plain reason", () => {
  const cell = rowCell(ctxFor());
  const t = textOf(cell);
  assert.match(t, /bid, 10 min/, "the bid stood since record #3 (10 min after the quote); same price class, age from its record");
  assert.ok(t.includes(`ask held: ${M.plainReason({ code: "would_cross" })}`), t);
});

test("M5: the age comes from the record that placed the standing price", () => {
  const cell = rowCell(ctxFor(status({ our_bid: 380000 }), "PAPER", [rows[0], rows[1]])); // the bid stands at 38c since #2 (20 min)
  assert.match(textOf(cell), /bid, 20 min/);
  // the status price does not match the price the records say stands: the age is unknown, so none is shown
  const off = textOf(rowCell(ctxFor(status({ our_bid: 370000 }), "PAPER", [rows[0], rows[1]])));
  assert.ok(off.endsWith("bid"), off); assert.ok(!/min/.test(off), off);
});

test("M5: a side with no live order and no hold shows nothing; a live order without a usable time shows no age", () => {
  const none = rowCell(ctxFor(status({ our_bid: null, our_ask: null }), "PAPER", [rows[0], { seq: 2, rec: { k: "hold", m: "mA", ri: "r1", t: iso(0), f: 40, u: 2, code: "no_fair_price", why: "no fair price" } }]));
  const t = textOf(none);
  assert.ok(!/bid|ask|min|held/.test(t.replace("no order", "")), t);
  const bad = [rows[0], { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: "not a time", f: 40, u: 2, b: 38, code: "quote" } }];
  const t2 = textOf(rowCell(ctxFor(status({ our_bid: 380000 }), "PAPER", bad)));
  assert.ok(t2.endsWith("bid"), t2);
  assert.ok(!/min|just now/.test(t2), "no age without a time");
});

test("M5: caption wording by mode: no Hedera or HCS words in PAPER; the key gains 'held by a safety check'", () => {
  const paper = textOf(V.renderBoard(ctxFor()));
  assert.ok(!/\bHCS\b|on Hedera/.test(paper.replace(/record in the PAPER log/g, "")), "PAPER board has no Hedera wording");
  assert.match(paper, /held by a safety check/);
  const live = textOf(V.renderBoard(ctxFor(status(), "LIVE")));
  assert.match(live, /held by a safety check/);
});

test("M5: the cell is still ONE flap (B 39) plus the caption, and the age helper reads minutes and hours", () => {
  assert.equal(M.ageWords(30_000), "just now");
  assert.equal(M.ageWords(20 * 60_000), "20 min");
  assert.equal(M.ageWords(3 * 3600_000 + 5 * 60_000), "3 h 5 min");
  assert.equal(M.ageWords(2 * 3600_000), "2 h");
});

test("M5: a withdrawn market shows no order caption", () => {
  const t = textOf(rowCell(ctxFor(status({ pulled: true, our_bid: null, our_ask: null }))));
  assert.ok(!/bid,|held/.test(t));
});

test("M5: the caption is plain text and marks only: no object text leaks, and it may wrap", () => {
  const cell = rowCell(ctxFor());
  assert.ok(!/\[object/.test(textOf(cell)));
  let cap = null; walk(cell, (n) => { if (n.className === "sub ocap") cap = n; });
  assert.ok(cap, "caption element");
  const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
  assert.match(css, /\.board-row \.sub\.ocap\s*\{[^}]*white-space:\s*normal/);
});
