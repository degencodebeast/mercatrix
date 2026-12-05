// R120: recorded mirror-node pages -> decoded records in order, paging followed. No network: fetch is a fake.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { decodeMessage, readTopic } from "../js/mirror_reader.mjs";

const FIX = new URL("../../tests/fixtures/r111/", import.meta.url);
const page = (name) => JSON.parse(readFileSync(new URL(name, FIX), "utf8"));
const b64 = (obj) => Buffer.from(typeof obj === "string" ? obj : JSON.stringify(obj)).toString("base64");

const BASE = "https://testnet.mirrornode.hedera.com";
const TOPIC = "0.0.11735488";

function fakeFetch(routes, log = []) {
  return async (url) => {
    log.push(url);
    const hit = routes.get(url);
    if (hit === undefined) return { ok: false, status: 404, json: async () => ({}) };
    return { ok: true, status: 200, json: async () => hit };
  };
}

test("decodeMessage: base64 JSON message -> record with seq and consensus time", () => {
  const p1 = page("mirror_testnet_topic_messages_page1.json");
  const d = decodeMessage(p1.messages[0]);
  assert.equal(d.seq, 1);
  assert.equal(d.consensus, "1796421659.227494025");
  assert.deepEqual(d.rec, { kind: "hold", proto: "p4", ts: 1796421658 });
});

test("decodeMessage: UTF-8 text survives (a multi-byte clause)", () => {
  const m = { sequence_number: 7, consensus_timestamp: "1.000000001", message: b64({ k: "hold", cl: "price ≥ 60,000 €" }) };
  assert.equal(decodeMessage(m).rec.cl, "price ≥ 60,000 €");
});

test("decodeMessage: not JSON, not an object, or bad base64 -> null (never throws)", () => {
  const base = { sequence_number: 1, consensus_timestamp: "1.0" };
  assert.equal(decodeMessage({ ...base, message: b64("plain words") }), null);
  assert.equal(decodeMessage({ ...base, message: b64("[1,2]") }), null);
  assert.equal(decodeMessage({ ...base, message: "!!!not base64!!!" }), null);
  assert.equal(decodeMessage({ ...base }), null);
});

test("readTopic: follows links.next across the two recorded pages, in order", async () => {
  const p1 = page("mirror_testnet_topic_messages_page1.json");
  const p2 = page("mirror_testnet_topic_messages_page2.json");
  const first = `${BASE}/api/v1/topics/${TOPIC}/messages?limit=100&order=asc`;
  const log = [];
  const routes = new Map([[first, p1], [BASE + p1.links.next, p2]]);
  const out = await readTopic({ fetchFn: fakeFetch(routes, log), base: BASE, topicId: TOPIC });
  assert.deepEqual(log, [first, BASE + p1.links.next]);
  assert.equal(out.records.length, 1);
  assert.equal(out.records[0].seq, 1);
  assert.equal(out.pages, 2);
  assert.equal(out.skipped, 0);
});

test("readTopic: three synthetic pages keep sequence order and count skipped non-records", async () => {
  const mk = (seq, body) => ({ sequence_number: seq, consensus_timestamp: `${seq}.5`, message: b64(body) });
  const url = (n) => `/api/v1/topics/${TOPIC}/messages?limit=2&order=asc&page=${n}`;
  const routes = new Map([
    [`${BASE}/api/v1/topics/${TOPIC}/messages?limit=2&order=asc`, { messages: [mk(1, { k: "config" }), mk(2, "junk")], links: { next: url(2) } }],
    [BASE + url(2), { messages: [mk(3, { k: "hold" }), mk(4, { k: "quote" })], links: { next: url(3) } }],
    [BASE + url(3), { messages: [mk(5, { k: "pull" })], links: { next: null } }],
  ]);
  const out = await readTopic({ fetchFn: fakeFetch(routes), base: BASE, topicId: TOPIC, limit: 2 });
  assert.deepEqual(out.records.map((r) => r.seq), [1, 3, 4, 5]);
  assert.deepEqual(out.records.map((r) => r.rec.k), ["config", "hold", "quote", "pull"]);
  assert.equal(out.skipped, 1);
  assert.equal(out.pages, 3);
});

test("readTopic: HTTP error throws with the status (the page shows it, never fake data)", async () => {
  await assert.rejects(
    readTopic({ fetchFn: fakeFetch(new Map()), base: BASE, topicId: TOPIC }),
    /mirror node: HTTP 404/,
  );
});

test("readTopic: a next link that repeats a page stops the loop", async () => {
  const self = `/api/v1/topics/${TOPIC}/messages?limit=100&order=asc`;
  const routes = new Map([[BASE + self, { messages: [], links: { next: self } }]]);
  const out = await readTopic({ fetchFn: fakeFetch(routes), base: BASE, topicId: TOPIC });
  assert.equal(out.pages, 1);
  assert.equal(out.truncated, true);
});

test("readTopic: maxPages caps the walk and says so", async () => {
  const mk = (seq) => ({ sequence_number: seq, consensus_timestamp: `${seq}.0`, message: b64({ k: "hold" }) });
  const routes = new Map();
  for (let i = 1; i <= 5; i++) {
    const u = i === 1 ? `/api/v1/topics/${TOPIC}/messages?limit=1&order=asc` : `/api/v1/topics/${TOPIC}/messages?p=${i}`;
    routes.set(BASE + u, { messages: [mk(i)], links: { next: `/api/v1/topics/${TOPIC}/messages?p=${i + 1}` } });
  }
  const out = await readTopic({ fetchFn: fakeFetch(routes), base: BASE, topicId: TOPIC, limit: 1, maxPages: 3 });
  assert.equal(out.records.length, 3);
  assert.equal(out.truncated, true);
});
