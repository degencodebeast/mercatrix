// A raw reference id ("price_model:SAUCE:SAUCE-USD@2026-12-16T18:00Z") never reaches the reader: the text layer says "SAUCE price model". Records and the mirror stay as they are.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const RAW = "price_model:SAUCE:SAUCE-USD@2026-12-16T18:00Z";
const sauce = { k: "hold", m: "01a21f3a-0000-7000-8000-000000000001", ri: "r1", t: "2026-12-05T14:00:00Z", code: "still_stale", why: `still stale: ${RAW} (no quote)` };
const hbar = { k: "hold", m: "01a21f3b-0000-7000-8000-000000000002", ri: "r1", t: "2026-12-05T14:00:01Z", code: "still_stale", why: "still stale: price_model:HBAR:HBAR-USD@2026-12-16T18:00Z (no quote)" };

test("plainRefs: price_model:<SYMBOL>:<PAIR>@<time> becomes '<SYMBOL> price model'; other text stays", () => {
  assert.equal(M.plainRefs(`still stale: ${RAW} (no quote)`), "still stale: SAUCE price model (no quote)");
  assert.equal(M.plainRefs("a price_model:HBAR:HBAR-USD@2026-12-16T18:00Z, deribit:BTC (exchange time)"), "a HBAR price model, deribit:BTC (exchange time)");
  assert.equal(M.plainRefs("nothing to change"), "nothing to change");
  assert.equal(M.plainRefs(undefined), "");
});

test("the Why sentence of a still_stale hold names the price model in plain words, for SAUCE and for another symbol", () => {
  const s = M.whySentence(sauce, "SAUCE at or above $0.009", null);
  assert.ok(!/price_model|SAUCE-USD|@2026/.test(s), s);
  assert.match(s, /The SAUCE price model has no fresh price, so we do not quote\./);
  assert.match(M.whySentence(hbar, "HBAR at or above $0.05", null), /The HBAR price model has no fresh price, so we do not quote\./);
});

test("two stale sources are named together; a venue reference gets its venue's name; an unreadable text gets a plain fallback", () => {
  assert.match(M.plainReason({ code: "still_stale", why: `still stale: ${RAW} (no quote), deribit:BTC-30DEC26 (local time)` }), /^The SAUCE price model and Deribit have no fresh price, so we do not quote\.$/);
  assert.match(M.plainReason({ code: "still_stale", why: "still stale" }), /^A price source has no fresh price, so we do not quote\.$/);
});

test("a stale Pull says it pulled the orders for the same reason", () => {
  assert.match(M.whySentence({ ...sauce, k: "pull", code: "stale_reference", why: `stale reference: ${RAW} (local time)` }, "SAUCE", null), /We pulled our orders on .*The SAUCE price model has no fresh price, so we pulled our orders\./);
});

test("the board's selected decision, feed and receipt show no raw id; the record text disclosure stays verbatim", () => {
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } }, { seq: 2, rec: { ...sauce, ref: [RAW] } }];
  const run = M.splitRun(rows);
  const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:05Z", markets: [{ market: sauce.m, title: "SAUCE at or above $0.009", fair: 0.4, u: 0.02, foreign: [] }] };
  const ctx = { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], stale: { stale: false }, recMissing: false, nowMs: Date.parse("2026-12-05T14:00:10Z") };
  const visible = (el) => textOf(el);
  for (const [name, el] of [["selected", V.renderDecision(ctx)], ["feed", V.renderFeed(ctx, "all")], ["receipt", V.renderReceipt(ctx)]]) {
    const t = visible(el).replace(/still stale: price_model:SAUCE:SAUCE-USD@2026-12-16T18:00Z \(no quote\)/g, ""); // the verbatim record text in its closed disclosure is allowed
    assert.ok(!/price_model|SAUCE-USD@/.test(t), `${name}: ${t.match(/.{30}price_model.{40}/)?.[0]}`);
  }
  assert.match(visible(V.renderReceipt(ctx)), /References used\s*SAUCE price model/);
});
