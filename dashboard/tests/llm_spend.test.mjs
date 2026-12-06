// Ticket 25 item 9: the status strip says "LLM spend USD x of 4.00" from /status.llm_spent_usd and the cap in the config record.
// No call count is stored in /status, so none is shown. A missing number is left out, never made up.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
globalThis.matchMedia = () => ({ matches: false });
const { renderHeader } = await import("../js/header.mjs");
const { splitRun, staleness } = await import("../js/model.mjs");

const NOW = Date.parse("2026-12-05T14:00:20Z");
const rows = (cfg) => [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T14:00:00Z", cfg } }, { seq: 2, rec: { k: "hold", ri: "r1", m: "m1", t: "2026-12-05T14:00:10Z" } }];
const status = (over = {}) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:15Z", capital_used_usd: 0, capital_cap_usd: 4, breaker_trips: 0, open_orders: 0, markets: [], source_ages_s: {}, loss_today_usd: 0, llm_spent_usd: 0.137, ...over });
const strip = (st, cfg = { cap: 4, llm: 4 }) => {
  const data = { rows: rows(cfg), status: st, starting: false, errors: [], count: 2 };
  return textOf(renderHeader({ cfg: { MODE: "PAPER", API_BASE_URL: "" }, data, run: splitRun(data.rows), rows: [], stale: staleness(st, NOW) }, "board", NOW, NOW));
};

test("25-9: the strip shows the spend with two decimals and the cap from the config record", () => {
  assert.match(strip(status()), /LLM spend USD 0\.14 of 4\.00/);
  assert.match(strip(status({ llm_spent_usd: 3.5 }), { llm: 6 }), /LLM spend USD 3\.50 of 6\.00/);
});

test("25-9: no call count is shown (no field carries it)", () => {
  assert.doesNotMatch(strip(status()), /calls?\b/);
});

test("25-9: no cap in the config record: the spend shows alone; no spend number: nothing about LLM spend", () => {
  const t = strip(status(), { cap: 4 });
  assert.match(t, /LLM spend USD 0\.14(?! of)/);
  assert.doesNotMatch(strip(status({ llm_spent_usd: undefined })), /LLM spend/);
  assert.doesNotMatch(strip(status({ llm_spent_usd: "x" })), /LLM spend/);
});

test("25-9: while the agent is starting there is no spend line", () => {
  const data = { rows: [], status: null, starting: true, errors: [], count: 0 };
  assert.doesNotMatch(textOf(renderHeader({ cfg: { MODE: "PAPER", API_BASE_URL: "" }, data, run: splitRun([]), rows: [], stale: { stale: false } }, "board", NOW, NOW)), /LLM spend/);
});
