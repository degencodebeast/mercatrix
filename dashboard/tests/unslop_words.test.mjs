// Leftover unslop words (UNSLOP_MERGED_0510Z.md): "Rule match", the Account filter's meaning, the scheduled-event line, AI for LLM in user text, "price buffer".
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const P = await import("../js/views_panels.mjs");
const js = (f) => readFileSync(new URL(`../js/${f}`, import.meta.url), "utf8");

const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", f: 33, u: 5, d: 2, b: 28, a: 38, mc: "ADJUSTABLE", code: "quote", ev: "test event", why: 'event "test event" +5.0c; F 33c' } },
  { seq: 3, rec: { k: "state", ri: "r1", t: "2026-12-05T14:00:10Z", to: "HALTED", cz: "daily_loss" } }];
const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:20Z", markets: [{ market: "mA", title: "T", fair: 0.33, u: 0.05, foreign: [] }] };
const ctx = () => { const run = M.splitRun(rows); return { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], stale: { stale: false }, recMissing: false, nowMs: Date.parse("2026-12-05T14:01:00Z") }; };

test("1: 'Rule match' replaces 'Match class' in every text a reader sees; the code names keep (rec.mc, a.match)", () => {
  assert.ok(!/Match class/.test(js("views_board.mjs").replace(/\/\/.*$/gm, "") + js("views_panels.mjs").replace(/\/\/.*$/gm, "")), "no 'Match class' in the page text");
  assert.match(textOf(V.renderReceipt(ctx())), /Rule match\s*ADJUSTABLE/);
  const failed = P.renderAnswer({ match: null, reasons: ["no_llm_key"], label: "x", fair: null, refs: [] }, false, false);
  assert.match(textOf(failed), /so there is no Rule match\./);
  assert.match(textOf(P.renderAnswer({ match: "SAME", would: "hold", reasons: [], label: "x", fair: null }, false, false)), /Rule match SAME\./);
});

test("2: the Account filter says what it holds: the trading-state records (halted, reducing, active) and their cause", () => {
  const el = V.renderFeed(ctx(), "state");
  const t = textOf(el);
  assert.match(t, /Account events: changes of the trading state \(halted, reducing, active\) and their cause/);
  const filters = []; walk(el, (n) => { if (n.attrs?.["data-filter"] === "state") filters.push(n); });
  assert.match(filters[0].attrs.title, /Account events/);
  assert.ok(!/Account events: changes/.test(textOf(V.renderFeed(ctx(), "all"))), "the line shows only on the Account filter");
});

test("3: a scheduled event reads 'Scheduled event (test): spread +5.0c', never the raw event \"test event\" +5.0c", () => {
  assert.equal(M.plainRefs('event "test event" +5.0c; F 33c'), "Scheduled event (test): spread +5.0c; F 33c");
  assert.equal(M.plainRefs('event "FOMC" +2.5c; x'), "Scheduled event (FOMC): spread +2.5c; x");
  assert.equal(M.eventClause({ why: 'event "test event" +5.0c; F 33c' }), "Scheduled event (test): spread +5.0c");
  assert.equal(M.eventClause({ why: "F 33c" }), null);
  const s = M.whySentence(ctx().run.decisions[0].rec, "T", null);
  assert.match(s, /Scheduled event \(test\): spread \+5\.0c/);
  assert.ok(!/event "test event"/.test(s));
});

test("4: AI, not LLM, where a reader sees it: the reasons of a failed AI read are in plain words", () => {
  assert.equal(M.reasonWord("no_llm_key"), "no AI key");
  assert.equal(M.reasonWord("llm_cap"), "the AI spending limit was reached");
  assert.equal(M.reasonWord("llm_fail"), "the AI call failed");
  assert.equal(M.reasonWord("something_else"), "something_else");
  const failed = P.renderAnswer({ match: null, reasons: ["no_llm_key", "llm_cap"], label: "x", fair: null, refs: [] }, false, false);
  assert.match(textOf(failed), /No rule read happened \(no AI key, the AI spending limit was reached\)/);
  assert.ok(!/LLM|llm/.test(textOf(failed)));
});

test("5: the receipt says 'price buffer', not 'half-spread'", () => {
  const t = textOf(V.renderReceipt(ctx()));
  assert.match(t, /give or take 5c, price buffer 2c/);
  assert.ok(!/half-spread/.test(t));
});
