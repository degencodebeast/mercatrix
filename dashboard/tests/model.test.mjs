import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { decodeMessage } from "../js/mirror_reader.mjs";
import {
  splitRun, policyBadge, shortId, clausePreview, headline, plainReason, whySentence, pipelineFor,
  pulse, isStarting, boardRows, STARTING_WARN_MS, hashscanBase, timelinePoints,
} from "../js/model.mjs";

const cfg = (ri, ph = "a".repeat(64)) => ({ seq: 1, rec: { k: "config", ri, ph, t: "2026-12-05T14:00:00Z" } });
const dec = (seq, ri, rec) => ({ seq, rec: { ri, m: "mkt-1", t: "2026-12-05T14:01:00Z", ...rec } });

test("splitRun: the latest config record is the run; rows join on ri only", () => {
  const rows = [cfg("old00000"), dec(2, "old00000", { k: "hold" }), cfg("new11111"), dec(4, "new11111", { k: "quote" }), dec(5, "other999", { k: "hold" })];
  const r = splitRun(rows);
  assert.equal(r.config.rec.ri, "new11111");
  assert.deepEqual(r.decisions.map((d) => d.seq), [4]);
});

test("splitRun: no config record -> no run (nothing shown as a run)", () => {
  const r = splitRun([dec(1, "x", { k: "hold" })]);
  assert.equal(r.config, null);
  assert.equal(r.decisions.length, 0);
});

test("policyBadge: match, changed, and unknown when /status has no hash", () => {
  const c = cfg("r");
  assert.equal(policyBadge(c, { policy_hash: "a".repeat(64) }).state, "match");
  assert.equal(policyBadge(c, { policy_hash: "b".repeat(64) }).state, "changed");
  assert.equal(policyBadge(c, { state: "starting" }).state, "unknown");
  assert.equal(policyBadge(null, null).state, "unknown");
});

test("shortId: first 8 hex of sha256 of the UAID (R48)", async () => {
  const uaid = "uaid:aid:fixture;nativeId=hedera:mainnet:0.0.1234";
  const want = createHash("sha256").update(uaid).digest("hex").slice(0, 8);
  assert.equal(await shortId(uaid), want);
  assert.equal(await shortId(uaid, undefined), want); // default subtle exists in node 24
});

test("clausePreview (R130): a clause ending in ... is a cut preview, never the whole rule", () => {
  assert.deepEqual(clausePreview("observation single_reading vs any_time..."), { text: "observation single_reading vs any_time", cut: true });
  assert.deepEqual(clausePreview("full clause"), { text: "full clause", cut: false });
  assert.equal(clausePreview(undefined), null);
});

test("headline (R134): a Refuse that carries cancels is ONE line", () => {
  assert.equal(headline({ k: "refuse", why: "cancelled bid 28c; rules differ" }), "Refuse, cancelled bid 28c");
  assert.equal(headline({ k: "hold", why: "cancelled bid 28c, ask 72c; would cross", rph: "cancel" }), "Hold, cancelled bid 28c, ask 72c");
  assert.equal(headline({ k: "refuse", rph: "cancel", why: "[verify stand-in] cancelled bid 28c; rules differ" }), "Refuse, cancelled bid 28c");
  assert.equal(headline({ k: "quote", why: "F 30c" }), "Quote");
  assert.equal(headline({ k: "reprice", rph: "place", why: "x" }), "Reprice (place step)");
});

test("plainReason (1.4 #11): venue_seed, would_cross and outside_tick_band read in plain words", () => {
  assert.match(plainReason({ code: "venue_seed", sxg: 3.21 }), /seed account.*USD 3\.21/);
  assert.match(plainReason({ code: "would_cross" }), /cross an order/);
  assert.match(plainReason({ code: "outside_tick_band" }), /5c to 95c/);
  assert.equal(plainReason({ code: "something_new" }), null);
});

test("whySentence: built from the record fields, with the market title", () => {
  const s = whySentence({ k: "quote", m: "mkt-1", b: 28, a: 34, f: 31, u: 3 }, "BTC at or above 60k");
  assert.match(s, /quoted \u201cBTC at or above 60k\u201d: bid 28c, ask 34c/i);
  assert.match(s, /fair 31c give or take 3c/i);
  assert.match(whySentence({ k: "hold", m: "mkt-1", code: "would_cross" }, "BTC"), /held on \u201cBTC\u201d.*cross/i);
});

test("pipelineFor: Refuse stops at Match class; later steps not reached; HCS passed", () => {
  const p = pipelineFor({ k: "refuse", mc: "DIFFERENT", code: "different" }, 7);
  assert.deepEqual(p.map((c) => c.status), ["passed", "stopped", "notreached", "notreached", "notreached", "notreached", "passed"]);
  assert.equal(p[6].result, "PAPER log #7");
  assert.equal(p[6].step, "Record");
  assert.equal(pipelineFor({ k: "quote" }, 7, "LIVE")[6].result, "Hedera log (HCS) #7");
  assert.equal(pipelineFor({ k: "quote" }, 7, "LIVE")[6].step, "Record on Hedera");
});

test("pipelineFor: veto hold is held at LLM review; Reprice has review 'not needed'", () => {
  const v = pipelineFor({ k: "hold", code: "veto_hold", rv: { v: "hold", c: "x" }, f: 1.1, u: 3 }, 2);
  assert.equal(v[4].status, "held");
  assert.equal(v[4].result, "held");
  const q = pipelineFor({ k: "reprice", rph: "place", b: 28, a: 34, f: 30, u: 3, mc: "SAME" }, 3);
  assert.equal(q[4].result, "not needed (reprice)");
  assert.equal(q[4].status, "skipped");
  assert.equal(q[5].result, "signed order, off-chain");
});

test("pipelineFor: would_cross Hold stops at Risk gate", () => {
  const p = pipelineFor({ k: "hold", code: "would_cross", mc: "SAME", f: 30, u: 3 }, 9);
  assert.equal(p[3].status, "held");
  assert.equal(p[5].status, "notreached");
});

test("isStarting + pulse (F-06-3): starting shows the time; after 5 minutes a warning", () => {
  const t0 = Date.parse("2026-12-05T14:07:30Z");
  assert.equal(isStarting({ state: "starting" }), true);
  assert.equal(isStarting({ state: "ACTIVE", markets: [] }), false);
  const early = pulse({ state: "starting" }, t0, t0 + 60_000);
  assert.equal(early.kind, "starting");
  assert.equal(early.text, "starting since 14:07 UTC");
  const late = pulse({ state: "starting" }, t0, t0 + STARTING_WARN_MS);
  assert.equal(late.kind, "warn");
  assert.match(late.text, /agent not ticking/);
});

test("pulse: a status older than 30 s is 'not ticking'; a fresh one is ok; none is no data", () => {
  const now = Date.parse("2026-12-05T14:10:00Z");
  assert.equal(pulse({ at: "2026-12-05T14:09:50Z" }, now, now).kind, "ok");
  assert.equal(pulse({ at: "2026-12-05T14:00:00Z" }, now, now).kind, "warn");
  assert.equal(pulse(null, now, now).kind, "nodata");
});

test("boardRows: starting status gives rows from records only, never live numbers", () => {
  const d = [dec(2, "r", { k: "hold", f: 1.1, u: 3 })];
  const rows = boardRows({ state: "starting" }, d);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].hasStatus, false);
  assert.equal(rows[0].venueBid, null);
  assert.equal(rows[0].fair, 1.1);
});

test("boardRows: /status market facts: cents from micros, seed flag at the best bid", () => {
  const st = { markets: [{ market: "mkt-1", title: "BTC", best_bid: 520000, best_ask: null, fair: 0.3, u: 0.03,
    our_bid: 280000, our_ask: null, pulled: false, foreign: [[520000, 2, true]] }] };
  const [r] = boardRows(st, []);
  assert.equal(r.venueBid, 52);
  assert.equal(r.seed, true);
  assert.equal(r.fair, 30);
  assert.equal(r.ourBid, 28);
  assert.equal(r.ourAsk, null);
});

test("hashscanBase: testnet mirror -> testnet HashScan", () => {
  assert.equal(hashscanBase("https://testnet.mirrornode.hedera.com"), "https://hashscan.io/testnet");
  assert.equal(hashscanBase("https://mainnet.mirrornode.hedera.com"), "https://hashscan.io/mainnet"); // an older URL form
  assert.equal(hashscanBase("https://mainnet-public.mirrornode.hedera.com"), "https://hashscan.io/mainnet");
});

test("timelinePoints: one marker per Decision of the market and per state record that names it, by seq", () => {
  const d = [dec(2, "r", { k: "quote", f: 30, u: 3, b: 27, a: 33 }), dec(5, "r", { k: "hold", code: "x" })];
  const s = [{ seq: 3, rec: { k: "state", m: "mkt-1", cz: "stale_ref", to: "REDUCING", t: "t" } }, { seq: 4, rec: { k: "state", cz: "x", to: "HALTED", t: "t" } }];
  assert.deepEqual(timelinePoints(d, s, "mkt-1").map((p) => [p.seq, p.kind]), [[2, "quote"], [3, "state"], [5, "hold"]]);
});

test("policyBadge: no config or no status hash -> NO DATA text, never match or changed", () => {
  const c = cfg("r");
  assert.deepEqual(policyBadge(null, { policy_hash: "a".repeat(64) }), { state: "unknown", text: "policy hash: no data to compare" });
  assert.equal(policyBadge(c, null).state, "unknown");
  assert.equal(policyBadge({ rec: {} }, { policy_hash: "a" }).state, "unknown");
  assert.equal(policyBadge(c, { policy_hash: "" }).state, "unknown");
});

test("isStarting: only the bare starting payload; a real status never counts", () => {
  assert.equal(isStarting({ state: "starting" }), true);
  assert.equal(isStarting({ state: "starting", trading_state: "ACTIVE" }), false);
  assert.equal(isStarting({ state: "starting", markets: [] }), true, "markets alone do not make a real status");
  assert.equal(isStarting(null), false);
  assert.equal(isStarting({ trading_state: "ACTIVE" }), false);
});

test("boardRows: a starting payload never gives live book values, even if it carried markets", () => {
  const rows = boardRows({ state: "starting", markets: [{ market: "m9", title: "X", best_bid: 500000, fair: 0.5, foreign: [] }] }, []);
  assert.deepEqual(rows, []);
});

test("decodeMessage: invalid UTF-8 bytes are not decoded with replacement characters (fatal decoder)", () => {
  const bad = Buffer.from([0x7b, 0x22, 0x6b, 0x22, 0x3a, 0x22, 0xff, 0xfe, 0x22, 0x7d]).toString("base64");
  assert.equal(decodeMessage({ sequence_number: 1, consensus_timestamp: "1.0", message: bad }), null);
});
