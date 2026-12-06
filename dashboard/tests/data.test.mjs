// data.mjs loadAll: PAPER and LIVE branches, "starting" versus a real status, errors reported not hidden.
import { test } from "node:test";
import assert from "node:assert/strict";
import { loadAll, createCache } from "../js/data.mjs";
import { fakeMirror } from "./helpers.mjs";

const json = (body, ok = true, status = 200) => ({ ok, status, json: async () => body });
const PAPER = { MODE: "PAPER", API_BASE_URL: "http://api.test", HCS_TOPIC_ID: "", MIRROR_BASE_URL: "https://m.example" };
const LIVE = { MODE: "LIVE", API_BASE_URL: "http://api.test", HCS_TOPIC_ID: "0.0.99", MIRROR_BASE_URL: "https://m.example" };
const REAL_STATUS = { trading_state: "ACTIVE", at: "2026-12-05T14:00:00Z", markets: [], policy_hash: "ab", mode: "PAPER" };

test("PAPER: reads /records and /status, never the mirror node", async () => {
  const urls = [];
  const f = async (u) => { urls.push(u); return u.endsWith("/records") ? json([{ seq: 1, rec: { k: "config" } }]) : json(REAL_STATUS); };
  const d = await loadAll(PAPER, f, createCache());
  assert.deepEqual(urls.sort(), ["http://api.test/records", "http://api.test/status"]);
  assert.equal(d.rows.length, 1);
  assert.equal(d.starting, false);
  assert.deepEqual(d.status, REAL_STATUS);
  assert.equal(d.records_source, "GET /records");
});

test("starting payload: starting=true and status=null (no data yet, never a live state)", async () => {
  const f = async (u) => (u.endsWith("/records") ? json([]) : json({ state: "starting" }));
  const d = await loadAll(PAPER, f, createCache());
  assert.equal(d.starting, true);
  assert.equal(d.status, null);
});

test("a real status is not 'starting'", async () => {
  const f = async (u) => (u.endsWith("/records") ? json([]) : json({ ...REAL_STATUS, state: "starting" }));
  const d = await loadAll(PAPER, f, createCache());
  assert.equal(d.starting, false);
  assert.equal(d.status.trading_state, "ACTIVE");
});

test("LIVE: records come from the mirror node, status from the API; PAPER /records is not called", async () => {
  const m = fakeMirror(5, "0.0.99");
  const urls = [];
  const f = async (u) => { urls.push(u); return u.endsWith("/status") ? json({ ...REAL_STATUS, mode: "LIVE" }) : m.fetchFn(u); };
  const d = await loadAll(LIVE, f, createCache());
  assert.equal(d.rows.length, 5);
  assert.equal(d.records_source, "mirror node");
  assert.ok(!urls.some((u) => u.endsWith("/records")));
  assert.deepEqual(d.errors, []);
});

test("LIVE without a topic id reports an error and shows no rows", async () => {
  const d = await loadAll({ ...LIVE, HCS_TOPIC_ID: "" }, async () => json({ ...REAL_STATUS }), createCache());
  assert.equal(d.rows.length, 0);
  assert.match(d.errors.join(" "), /HCS_TOPIC_ID/);
});

test("a failed /records read is reported, rows stay empty, status still loads", async () => {
  const f = async (u) => (u.endsWith("/records") ? json({}, false, 404) : json(REAL_STATUS));
  const d = await loadAll(PAPER, f, createCache());
  assert.equal(d.rows.length, 0);
  assert.match(d.errors[0], /records: HTTP 404/);
  assert.equal(d.status.trading_state, "ACTIVE");
});

test("mode mismatch between config.js and the agent is reported", async () => {
  const f = async (u) => (u.endsWith("/records") ? json([]) : json({ ...REAL_STATUS, mode: "LIVE" }));
  const d = await loadAll(PAPER, f, createCache());
  assert.match(d.errors.join(" "), /mode mismatch.*PAPER.*LIVE/);
});

// R2: the live counter is the topic's newest sequence number, from real reads only.
test("count: LIVE = newest sequence number from the incremental reader; a new record at N+1 shows N+1 on the next poll", async () => {
  const m = fakeMirror(10, "0.0.99");
  const f = async (u) => (u.endsWith("/status") ? json({ ...REAL_STATUS, mode: "LIVE" }) : m.fetchFn(u));
  const cache = createCache();
  assert.equal((await loadAll(LIVE, f, cache)).count, 10);
  assert.equal((await loadAll(LIVE, f, cache)).count, 10);
  m.grow(1);
  assert.equal((await loadAll(LIVE, f, cache)).count, 11);
});

test("count: PAPER = newest line number of the PAPER log; a failed read gives null, never a made-up number", async () => {
  const f = async (u) => (u.endsWith("/records") ? json([{ seq: 4, rec: { k: "hold" } }, { seq: 5, rec: { k: "hold" } }]) : json(REAL_STATUS));
  assert.equal((await loadAll(PAPER, f, createCache())).count, 5);
  const bad = async (u) => (u.endsWith("/records") ? json({}, false, 500) : json(REAL_STATUS));
  assert.equal((await loadAll(PAPER, bad, createCache())).count, null);
});

// Hotfix: the header counter said "1 records on Hedera" while the topic was at #11 or more.
test("count: the largest sequence over the rows, never the last row's (a pinned run record is not the newest)", async () => {
  const f = async (u) => (u.endsWith("/records") ? json([{ seq: 11, rec: { k: "hold" } }, { seq: 1, rec: { k: "config" } }]) : json(REAL_STATUS));
  assert.equal((await loadAll(PAPER, f, createCache())).count, 11, "rows listed with the run's config record (seq 1) last");
  const empty = async (u) => (u.endsWith("/records") ? json([]) : json(REAL_STATUS));
  assert.equal((await loadAll(PAPER, empty, createCache())).count, 0, "empty as before");
});

test("count: LIVE with the run's config pinned from far back still counts the newest topic sequence", async () => {
  const m = fakeMirror(2500, "0.0.99", { 1: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } });
  const f = async (u) => (u.endsWith("/status") ? json({ ...REAL_STATUS, mode: "LIVE", config_seq: 1 }) : m.fetchFn(u));
  const d = await loadAll(LIVE, f, createCache());
  assert.equal(d.rows[0].seq, 1, "the pinned config is in the rows");
  assert.equal(d.count, 2500);
});

test("count: LIVE when the topic read gave nothing but the config record was pinned by its number: no count (null), never 1", async () => {
  const msg = Buffer.from(JSON.stringify({ k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" })).toString("base64");
  const f = async (u) => {
    if (u.endsWith("/status")) return json({ ...REAL_STATUS, mode: "LIVE", config_seq: 1 });
    if (/\/topics\/0\.0\.99\/messages\/1$/.test(new URL(u).pathname)) return json({ sequence_number: 1, consensus_timestamp: "1.0", message: msg });
    return json({ messages: [], links: { next: null } });
  };
  const d = await loadAll(LIVE, f, createCache());
  assert.deepEqual(d.rows.map((r) => r.seq), [1], "only the pinned record");
  assert.equal(d.count, null);
});
