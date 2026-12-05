// Ticket 25 item 10 (dashboard half): the status strip shows OUR read age of each price source and the loss today, from /status.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
globalThis.matchMedia = () => ({ matches: false });
const M = await import("../js/model.mjs");
const { renderHeader } = await import("../js/header.mjs");

const AT = Date.parse("2026-12-05T14:00:15Z");
const status = (over = {}) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:15Z", capital_used_usd: 0, capital_cap_usd: 4, breaker_trips: 0, open_orders: 0,
  markets: [], source_ages_s: { deribit: 4, "price_model:HBAR": 40, polymarket: 12.4 }, loss_today_usd: 0.25, ...over });

test("25-10: sources are named for people and their age grows with the time since the status", () => {
  assert.deepEqual(M.sourceAges(status(), AT).map((s) => [s.name, s.ageS]), [["Chainlink (HBAR)", 40], ["Deribit", 4], ["Polymarket", 12]]);
  assert.deepEqual(M.sourceAges(status(), AT + 7000).map((s) => [s.name, s.ageS]), [["Chainlink (HBAR)", 47], ["Deribit", 11], ["Polymarket", 19]]);
});

test("25-10: no source ages (old agent, empty, bad values): an empty list, never a made-up age", () => {
  assert.deepEqual(M.sourceAges({ at: status().at }, AT), []);
  assert.deepEqual(M.sourceAges(status({ source_ages_s: {} }), AT), []);
  assert.deepEqual(M.sourceAges(status({ source_ages_s: { deribit: "x", polymarket: null, kalshi: -1, bad: NaN } }), AT), []);
  assert.deepEqual(M.sourceAges(status({ at: "nope" }), AT).length, 3);
});

const mk = (st, now) => ({ cfg: { MODE: "PAPER", API_BASE_URL: "", MIRROR_BASE_URL: "x" }, data: { rows: [], status: st, starting: false, errors: [], count: 0 }, run: M.splitRun([]), rows: [], stale: M.staleness(st, now) });

test("25-10: the status strip says 'read Deribit 4 s ago' for each source, and the loss today", () => {
  const t = textOf(renderHeader(mk(status(), AT), "board", AT, AT));
  assert.match(t, /read Deribit 4 s ago/);
  assert.match(t, /read Chainlink \(HBAR\) 40 s ago/);
  assert.match(t, /loss today USD 0\.25/);
});

test("25-10: without the new fields the strip is as before", () => {
  const old = { ...status() };
  delete old.source_ages_s; delete old.loss_today_usd;
  const t = textOf(renderHeader(mk(old, AT), "board", AT, AT));
  assert.doesNotMatch(t, /read Deribit|loss today/);
});

test("25-10: a null loss (before the first tick folded one) is not shown as 0", () => {
  assert.doesNotMatch(textOf(renderHeader(mk(status({ loss_today_usd: null }), AT), "board", AT, AT)), /loss today/);
});
