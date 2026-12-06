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
  for (const w of ["Max funds in use", "Order size", "Max position per market", "Session loss stop", "Daily loss stop", "Minimum half-spread", "Check interval",
    "Price data max age before pulling quotes", "Max price age per source", "Safety stops before HALT", "Take path live", "Max AI spend", "Volatility estimate settings",
    "Fair-price uncertainty settings", "Venue seed accounts", "Prism contract", "USDC token"]) assert.ok(t.includes(w), w);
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
  assert.match(sls, /only reduces what it holds/);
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
