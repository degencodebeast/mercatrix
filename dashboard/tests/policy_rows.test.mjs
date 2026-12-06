// Policy plain rows: a plain name, the value read from the config record's Policy summary, a short meaning, and the raw key.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const { renderPolicy, policyRows } = await import("../js/views_panels.mjs");

const mk = (cfg) => ({ run: { config: { seq: 1, rec: { k: "config", ph: "f".repeat(64), cfg } } } });
const CFG = { mode: "PAPER", cap: 4, unit: 1, inv: 1, sls: 2, dls: 3, dmin: 0.02, tick: 10, stale: 120, trips: 3, take: false, llm: 4,
  seed: ["0.0.10942344"], prism: "0.0.12345", usdc: "0.0.456858",
  sw: { chainlink: 1200, deribit: 120, polymarket: 120, saucerswap: 360 }, ewma: { s0: 0.7, hl: 3600, fl: 0.05 },
  pr: { sf: 0.02, ar: 0.02, hl: 3600, ab: 0.01, s1: 0.02, wf: 0.005 } };
const rowEls = (el) => { const out = []; walk(el, (n) => { if (n.tag === "tr" && n.attrs?.["data-key"]) out.push(n); }); return out; };

test("policy rows: every cfg key has one row with its plain name, value, meaning and the raw key", () => {
  const rows = rowEls(renderPolicy(mk(CFG)));
  assert.deepEqual(rows.map((r) => r.attrs["data-key"]).sort(), Object.keys(CFG).sort());
  for (const r of rows) {
    const t = textOf(r);
    assert.ok(t.includes(r.attrs["data-key"]), `the raw key ${r.attrs["data-key"]} is in its row`);
    assert.equal(r.children.length, 3, "name, value, meaning");
  }
});

test("policy rows: the plain names and meanings from the merged list", () => {
  const t = textOf(renderPolicy(mk(CFG)));
  for (const w of ["Money limit", "Order size", "Most it may hold per market", "Loss limit per session", "Loss limit per day", "Distance from fair price", "Check interval",
    "Price data max age before pulling quotes", "Max price age per source", "Safety stops before HALT", "Taking orders", "AI spending limit", "Volatility estimate settings",
    "Fair-price uncertainty settings", "Prism\u2019s starting accounts", "Prism contract", "USDC token"]) assert.ok(t.includes(w), w);
});

test("policy rows: every value comes from the Policy summary, never typed in the view", () => {
  const other = { ...CFG, cap: 9.5, unit: 2.5, sls: 7, tick: 15, stale: 99, trips: 5, take: true, llm: 12.5, dmin: 0.03,
    sw: { chainlink: 11, deribit: 22, polymarket: 33, saucerswap: 44 }, ewma: { s0: 0.9, hl: 7, fl: 0.01 }, seed: ["0.0.1", "0.0.2"] };
  const t = textOf(renderPolicy(mk(other)));
  for (const w of ["9.5", "2.5", "USD 7", "15 s", "99 s", "12.5", "0.03 (3c)", "Chainlink 11 s", "Deribit 22 s", "Polymarket 33 s", "SaucerSwap 44 s", "start 0.9", "half-life 7 s", "floor 0.01", "0.0.1, 0.0.2"]) assert.ok(t.includes(w), w);
  assert.ok(!t.includes("1200"), "no value from the first fixture leaks in");
  const byKey = Object.fromEntries(policyRows(other).map((r) => [r.key, r.value]));
  assert.equal(byKey.take, "on");
  assert.equal(policyRows(CFG).find((r) => r.key === "take").value, "off");
});

test("policy rows: the loss-stop meaning names no number it does not have; the take row says what off means", () => {
  const rows = policyRows(CFG);
  const sls = rows.find((r) => r.key === "sls").meaning;
  assert.ok(!/\d/.test(sls), "no hard-coded fraction in the meaning");
  assert.match(sls, /we only reduce what we hold/);
  assert.match(rows.find((r) => r.key === "take").meaning, /never sends a take order/);
  assert.match(rows.find((r) => r.key === "trips").meaning, /since the last restart/);
});

test("policy rows: no row for markets (markets are not a Policy setting); an unknown key still shows with its raw key", () => {
  const rows = policyRows({ ...CFG, future: 7 });
  assert.ok(!rows.some((r) => /^markets?$/i.test(r.key) || /^markets?$/i.test(r.name)), "no markets row");
  const f = rows.find((r) => r.key === "future");
  assert.equal(f.value, "7");
  assert.equal(f.name, "future");
  assert.equal(policyRows(CFG).length, Object.keys(CFG).length);
});

test("policy rows: no config record shows the banner and no rows; the full hash stays", () => {
  const none = textOf(renderPolicy({ run: { config: null } }));
  assert.match(none, /No config record yet/);
  assert.ok(textOf(renderPolicy(mk(CFG))).includes("f".repeat(64)));
});

const statusOf = (over = {}) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:00Z", capital_used_usd: 2.5, loss_today_usd: 0.75, llm_spent_usd: 0.27, ...over });
const withStatus = (status, nowMs = Date.parse("2026-12-05T14:00:08Z")) => ({ ...mk(CFG), data: { status }, nowMs });

test("policy live state: In use now, Lost so far today and Spent come from the newest status, with its age", () => {
  const el = renderPolicy(withStatus(statusOf()));
  const t = textOf(el);
  assert.match(t, /In use now: USD 2\.50/);
  assert.match(t, /Lost so far today: USD 0\.75/);
  assert.match(t, /Spent: USD 0\.27/);
  assert.match(t, /status 8 s old/);
  const other = textOf(renderPolicy(withStatus(statusOf({ capital_used_usd: 1.25, loss_today_usd: 3, llm_spent_usd: 4 }))));
  for (const w of ["In use now: USD 1.25", "Lost so far today: USD 3.00", "Spent: USD 4.00"]) assert.ok(other.includes(w), w);
  assert.ok(!other.includes("2.50"), "nothing from the first status leaks in");
  const rows = Object.fromEntries(policyRows(CFG, statusOf()).map((r) => [r.key, r.live]));
  assert.equal(rows.cap, "In use now: USD 2.50"); assert.equal(rows.dls, "Lost so far today: USD 0.75"); assert.equal(rows.llm, "Spent: USD 0.27");
  assert.equal(rows.sls, null, "the status has no session loss, so none is shown");
});

test("policy live state: a field the status lacks shows nothing; no status shows no live line and no age", () => {
  const rows = Object.fromEntries(policyRows(CFG, statusOf({ loss_today_usd: undefined, llm_spent_usd: "x" })).map((r) => [r.key, r.live]));
  assert.equal(rows.cap, "In use now: USD 2.50");
  assert.equal(rows.dls, null); assert.equal(rows.llm, null);
  const none = textOf(renderPolicy({ ...mk(CFG), data: { status: null } }));
  assert.ok(!/In use now|Lost so far|Spent:|status \d+ s old/.test(none));
  assert.ok(policyRows(CFG, null).every((r) => r.live === null));
});

test("policy: no tick band row and no judge-try cap row (neither is read from data)", () => {
  const t = textOf(renderPolicy(withStatus(statusOf())));
  assert.ok(!/Prices Prism allows|5c to 95c|Judge-try|AI spending limit for tests/.test(t));
});

test("S1: live USD is rounded to 2 decimals in the Policy lines and the header strip (0.1 + 0.2, 1/3)", async () => {
  const rows = Object.fromEntries(policyRows(CFG, statusOf({ capital_used_usd: 0.1 + 0.2, loss_today_usd: 1 / 3, llm_spent_usd: 2 / 3 })).map((r) => [r.key, r.live]));
  assert.equal(rows.cap, "In use now: USD 0.30");
  assert.equal(rows.dls, "Lost so far today: USD 0.33");
  assert.equal(rows.llm, "Spent: USD 0.67");
  assert.ok(!/0\.30000/.test(textOf(renderPolicy(withStatus(statusOf({ capital_used_usd: 0.1 + 0.2 }))))));
  const { renderHeader } = await import("../js/header.mjs");
  const { splitRun, staleness } = await import("../js/model.mjs");
  const st = statusOf({ capital_used_usd: 0.1 + 0.2, capital_cap_usd: 4, loss_today_usd: 1 / 3, llm_spent_usd: 0.1 + 0.2, breaker_trips: 0, open_orders: 0, source_ages_s: {} });
  const NOW = Date.parse("2026-12-05T14:00:05Z");
  const head = textOf(renderHeader({ cfg: { MODE: "PAPER", API_BASE_URL: "" }, data: { status: st, rows: [], errors: [], starting: false, count: 1 }, run: splitRun([]), rows: [], stale: staleness(st, NOW) }, "board", NOW, NOW));
  assert.match(head, /money in use USD 0\.30 of 4\.00/);
  assert.match(head, /lost today USD 0\.33/);
  assert.match(head, /AI spend USD 0\.30/);
  assert.ok(!/0\.30000|0\.3333/.test(head));
});

test("S2: live lines show only when the status age is known (a status with no usable time shows none)", () => {
  for (const at of [undefined, "not a time", null]) {
    const t = textOf(renderPolicy(withStatus(statusOf({ at }))));
    assert.ok(!/In use now|Lost so far|Spent:/.test(t), `at=${at}`);
    assert.ok(!/status \d+ s old/.test(t));
  }
  assert.match(textOf(renderPolicy(withStatus(statusOf()))), /In use now: USD 2\.50/);
});

test("N1: a negative amount in the status shows no live line", () => {
  const rows = Object.fromEntries(policyRows(CFG, statusOf({ capital_used_usd: -1, loss_today_usd: -0.5, llm_spent_usd: -3 })).map((r) => [r.key, r.live]));
  assert.deepEqual([rows.cap, rows.dls, rows.llm], [null, null, null]);
  assert.equal(Object.fromEntries(policyRows(CFG, statusOf({ capital_used_usd: 0 })).map((r) => [r.key, r.live])).cap, "In use now: USD 0.00", "zero is a real value");
});

test("header: a status without capital fields shows no money-in-use fact, never NaN", async () => {
  const { renderHeader } = await import("../js/header.mjs");
  const { splitRun, staleness } = await import("../js/model.mjs");
  const st = { trading_state: "ACTIVE", at: "2026-12-05T14:00:00Z", markets: [] };
  const NOW = Date.parse("2026-12-05T14:00:05Z");
  const head = textOf(renderHeader({ cfg: { MODE: "PAPER", API_BASE_URL: "" }, data: { status: st, rows: [], errors: [], starting: false, count: 1 }, run: splitRun([]), rows: [], stale: staleness(st, NOW) }, "board", NOW, NOW));
  assert.ok(!/NaN|undefined/.test(head), head);
  assert.ok(!/money in use|safety stops|open orders/.test(head));
  const full = textOf(renderHeader({ cfg: { MODE: "PAPER", API_BASE_URL: "" }, data: { status: { ...st, capital_used_usd: 1, capital_cap_usd: 4, breaker_trips: 0, open_orders: 2 }, rows: [], errors: [], starting: false, count: 1 }, run: splitRun([]), rows: [], stale: staleness(st, NOW) }, "board", NOW, NOW));
  assert.match(full, /money in use USD 1\.00 of 4\.00/); assert.match(full, /safety stops 0/); assert.match(full, /open orders 2/);
});
