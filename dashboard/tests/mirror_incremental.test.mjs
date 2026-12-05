// M2: incremental LIVE read. The first load reads the newest N from the end; each poll reads only sequencenumber=gt:last.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readTopic } from "../js/mirror_reader.mjs";
import { loadAll, createCache, mergeRows } from "../js/data.mjs";
import { fakeMirror } from "./helpers.mjs";

const BASE = "https://m.example";
const TOPIC = "0.0.99";
const CFG = { MODE: "LIVE", HCS_TOPIC_ID: TOPIC, MIRROR_BASE_URL: BASE, API_BASE_URL: "" };
const withStatus = (mirror) => async (url) => (url.endsWith("/status") ? { ok: true, status: 200, json: async () => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:00Z", markets: [] }) } : mirror.fetchFn(url));

test("readTopic afterSeq: one call with sequencenumber=gt:N and order=asc", async () => {
  const m = fakeMirror(3000, TOPIC);
  const out = await readTopic({ fetchFn: m.fetchFn, base: BASE, topicId: TOPIC, afterSeq: 2998 });
  assert.equal(m.calls.length, 1);
  assert.match(m.calls[0], /order=asc/);
  assert.match(m.calls[0], /sequencenumber=gt%3A2998|sequencenumber=gt:2998/);
  assert.deepEqual(out.records.map((r) => r.seq), [2999, 3000]);
});

test("readTopic fromNewest: reads the newest maxRecords from the end and returns them ascending", async () => {
  const m = fakeMirror(3000, TOPIC);
  const out = await readTopic({ fetchFn: m.fetchFn, base: BASE, topicId: TOPIC, fromNewest: true, maxRecords: 250, limit: 100 });
  assert.equal(out.records.length, 250);
  assert.equal(out.records[0].seq, 2751);
  assert.equal(out.records[249].seq, 3000);
  assert.ok(out.records.every((r, i, a) => i === 0 || a[i - 1].seq < r.seq));
});

test("3000 messages: first load is bounded, a quiet poll is ONE call, a poll with news is ONE call", async () => {
  const m = fakeMirror(3000, TOPIC);
  const f = withStatus(m);
  const cache = createCache();
  const first = await loadAll(CFG, f, cache);
  const firstCalls = m.calls.length;
  assert.ok(firstCalls <= 21, `first load used ${firstCalls} mirror calls`);
  assert.equal(first.rows.at(-1).seq, 3000);
  m.calls.length = 0;
  await loadAll(CFG, f, cache);
  assert.equal(m.calls.length, 1);
  m.grow(7);
  m.calls.length = 0;
  const third = await loadAll(CFG, f, cache);
  assert.equal(m.calls.length, 1);
  assert.equal(third.rows.at(-1).seq, 3007);
  assert.equal(new Set(third.rows.map((r) => r.seq)).size, third.rows.length, "no duplicate sequence numbers");
});

test("a burst bigger than one poll's page cap never drops the newest: the next poll continues", async () => {
  const m = fakeMirror(10, TOPIC);
  const f = withStatus(m);
  const cache = createCache({ pollMaxPages: 2, limit: 100 });
  await loadAll(CFG, f, cache);
  m.grow(450);
  const a = await loadAll(CFG, f, cache);
  assert.equal(a.rows.at(-1).seq, 210, "two pages of 100 read after seq 10");
  assert.equal(a.behind, true);
  const b = await loadAll(CFG, f, cache);
  const c = await loadAll(CFG, f, cache);
  const d = await loadAll(CFG, f, cache);
  assert.equal(d.rows.at(-1).seq, 460);
  assert.equal(d.behind, false);
  assert.ok(b.rows.at(-1).seq > a.rows.at(-1).seq && c.rows.at(-1).seq > b.rows.at(-1).seq);
});

test("mergeRows keeps the newest N and always keeps the latest config and identity rows", () => {
  const mk = (seq, k) => ({ seq, rec: { k } });
  const held = [mk(1, "config"), mk(2, "identity"), ...Array.from({ length: 10 }, (_, i) => mk(i + 3, "hold"))];
  const out = mergeRows(held, [mk(13, "hold"), mk(14, "hold")], 5);
  assert.deepEqual(out.map((r) => r.seq), [1, 2, 10, 11, 12, 13, 14]);
});

// F2: a run older than the newest-2000 window keeps its config and identity: /status gives their sequence numbers.
import { splitRun } from "../js/model.mjs";
const SPECIAL = {
  1: { k: "config", ri: "r1", ph: "p".repeat(64), t: "2026-12-05T13:00:00Z", id: "abcd1234" },
  2: { k: "identity", id: "uaid:aid:fixture;nativeId=hedera:mainnet:0.0.1" },
};
const statusWith = (extra) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:00Z", markets: [], ...extra });
const fetchWith = (mirror, st) => async (url) => (url.endsWith("/status") ? { ok: true, status: 200, json: async () => st } : mirror.fetchFn(url));

test("config #1, identity #2, 2500 holds, new cache: config and identity found by sequence number (F2)", async () => {
  const m = fakeMirror(2502, TOPIC, SPECIAL);
  const d = await loadAll(CFG, fetchWith(m, statusWith({ config_seq: 1, identity_seq: 2 })), createCache());
  const run = splitRun(d.rows);
  assert.equal(run.config?.seq, 1);
  assert.equal(run.identity?.seq, 2);
  const single = m.calls.filter((u) => /\/messages\/\d+$/.test(u));
  assert.equal(single.length, 2, "two direct reads, no walk back");
  assert.equal(d.rows.at(-1).seq, 2502);
  m.calls.length = 0;
  await loadAll(CFG, fetchWith(m, statusWith({ config_seq: 1, identity_seq: 2 })), createCache(), {});
});

test("the pinned reads are made once per cache, not on every poll", async () => {
  const m = fakeMirror(2502, TOPIC, SPECIAL);
  const f = fetchWith(m, statusWith({ config_seq: 1, identity_seq: 2 }));
  const cache = createCache();
  await loadAll(CFG, f, cache);
  m.calls.length = 0;
  await loadAll(CFG, f, cache);
  assert.equal(m.calls.filter((u) => /\/messages\/\d+$/.test(u)).length, 0);
});

test("without config_seq in /status the old behaviour holds (no direct read)", async () => {
  const m = fakeMirror(2502, TOPIC, SPECIAL);
  const d = await loadAll(CFG, fetchWith(m, statusWith({})), createCache());
  assert.equal(m.calls.filter((u) => /\/messages\/\d+$/.test(u)).length, 0);
  assert.equal(splitRun(d.rows).config, null);
});

test("a failed pinned read is reported, not hidden", async () => {
  const m = fakeMirror(2502, TOPIC, SPECIAL);
  const d = await loadAll(CFG, fetchWith(m, statusWith({ config_seq: 9999, identity_seq: 2 })), createCache());
  assert.match(d.errors.join(" "), /9999/);
});

test("mergeRows: a row seen twice is kept once, and the result stays in sequence order", () => {
  const mk = (seq) => ({ seq, rec: { k: "hold" } });
  const out = mergeRows([mk(1), mk(2), mk(3)], [mk(3), mk(2), mk(4)], 100);
  assert.deepEqual(out.map((r) => r.seq), [1, 2, 3, 4]);
});
