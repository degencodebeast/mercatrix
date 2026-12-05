// Ticket 25 item 5 (rest): volatile /status fields stay out of the redraw key; the status strip says how old the newest record is.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
globalThis.matchMedia = () => ({ matches: false });
const M = await import("../js/model.mjs");
const { renderHeader } = await import("../js/header.mjs");

const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T14:00:00Z" } }, { seq: 2, rec: { k: "hold", ri: "r1", m: "m1", t: "2026-12-05T14:00:10Z" } }];
const status = (over = {}) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:15Z", capital_used_usd: 0, capital_cap_usd: 4, breaker_trips: 0, open_orders: 0,
  markets: [{ market: "m1", fair: 0.4 }], source_ages_s: { deribit: 4 }, loss_today_usd: 0, llm_spent_usd: 0.1, books: {}, ref_prices: {}, ...over });
const data = (st) => ({ rows, status: st, starting: false });

test("25-5: the redraw key ignores the fields that change every tick (status time, source ages, loss, LLM spend, books, ref prices)", () => {
  const a = M.redrawKey("board", data(status()));
  const b = M.redrawKey("board", data(status({ at: "2026-12-05T14:00:25Z", source_ages_s: { deribit: 14 }, loss_today_usd: 0.5, llm_spent_usd: 0.3,
    books: { m1: { bids: [[40, 1]], asks: [], read_at: "2026-12-05T14:00:25Z" } }, ref_prices: { deribit: { yes_prob: 0.4, market: "x", read_at: "2026-12-05T14:00:25Z" } } })));
  assert.equal(a, b);
  assert.equal(M.needsRedraw({ drawn: true, view: "board", lastKey: a, data: data(status({ source_ages_s: { deribit: 99 } })) }), false);
});

test("25-5: the key still follows what the body shows: a market's fair price, the trading state, a new record", () => {
  const a = M.redrawKey("board", data(status()));
  assert.notEqual(a, M.redrawKey("board", data(status({ markets: [{ market: "m1", fair: 0.45 }] }))));
  assert.notEqual(a, M.redrawKey("board", data(status({ trading_state: "HALTED" }))));
  assert.notEqual(a, M.redrawKey("board", { ...data(status()), rows: [...rows, { seq: 3, rec: { k: "hold" } }] }));
});

const NOW = Date.parse("2026-12-05T14:00:40Z");
const ctxOf = (rs, st = status()) => ({ cfg: { MODE: "PAPER", API_BASE_URL: "", MIRROR_BASE_URL: "x" }, data: { rows: rs, status: st, starting: false, errors: [], count: rs.length },
  run: M.splitRun(rs), rows: [], stale: M.staleness(st, NOW) });

test("25-5: the status strip says 'last record N s ago' from the newest record time", () => {
  assert.match(textOf(renderHeader(ctxOf(rows), "board", NOW, NOW)), /last record 30 s ago/);
});

test("25-5: no records, or a record without a usable time: the strip says nothing about it, never a made-up age", () => {
  assert.doesNotMatch(textOf(renderHeader(ctxOf([]), "board", NOW, NOW)), /last record/);
  assert.doesNotMatch(textOf(renderHeader(ctxOf([{ seq: 1, rec: { k: "config", ri: "r1" } }]), "board", NOW, NOW)), /last record/);
});
