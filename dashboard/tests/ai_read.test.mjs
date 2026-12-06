// Ticket 25 item 2c: receipt step 1 shows the AI's reading of the rules in one plain line, built only from the stored read fields
// that GET /rules/<market> serves (venue_read, ref_read). Wording is a fixed map per field value; an absent field leaves its words out.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

// the two fixture reads (tests/fixtures/identity/p3_reads.json: prism_btc_dec16 and poly_btc_dip_dec), fields as stored
const PRISM = { underlying: "BTC", observation: "single_reading", comparison: "ge", threshold: 60000, data_source: "chainlink", quote_currency: "USD",
  observation_time_utc: "2026-12-16T18:00:00Z", reference_period: null, evidence_quotes: ["Use the Chainlink BTC/USD proxy"] };
const DIP = { underlying: "BTC", observation: "any_time_in_period", comparison: "le", threshold: 60000, data_source: "binance", quote_currency: "USD",
  observation_time_utc: null, reference_period: null, evidence_quotes: ["any Binance 1 minute candle"] };
const FED = { underlying: "US_FED_FUNDS_TARGET", observation: "decision_outcome", comparison: "no_change", threshold: null, data_source: "fomc_statement", quote_currency: "none",
  observation_time_utc: null, reference_period: "2026-12" };

test("25-2c: readLine for the venue rule and for a rejected reference, from the fixture fields", () => {
  assert.equal(M.readLine(PRISM), "one Chainlink price at 18:00 UTC, Dec 16, at or above 60,000 USD.");
  assert.equal(M.readLine(DIP), "any Binance price in the period, at or below 60,000 USD.");
  assert.equal(M.readLine(FED), "the FOMC statement decision, no change, for 2026-12.");
});

test("25-2c: every word comes from a field: change a field and its words change; remove it and they go; nothing is added", () => {
  assert.equal(M.readLine({ ...PRISM, data_source: "binance" }), "one Binance price at 18:00 UTC, Dec 16, at or above 60,000 USD.");
  assert.equal(M.readLine({ ...PRISM, comparison: "lt", threshold: 0.05, quote_currency: "none" }), "one Chainlink price at 18:00 UTC, Dec 16, below 0.05.");
  assert.equal(M.readLine({ ...PRISM, observation_time_utc: null }), "one Chainlink price, at or above 60,000 USD.");
  assert.equal(M.readLine({ ...PRISM, threshold: null }), "one Chainlink price at 18:00 UTC, Dec 16.");
  assert.equal(M.readLine({ ...PRISM, data_source: "other" }), "one price at 18:00 UTC, Dec 16, at or above 60,000 USD.");
  assert.equal(M.readLine({ ...DIP, observation: "average_window" }), "an average of Binance prices, at or below 60,000 USD.");
  // for a period or a window the stored time is its END: it is not worded as a reading time
  assert.equal(M.readLine({ ...DIP, observation_time_utc: "2027-01-01T04:59:00Z", quote_currency: "USDT" }), "any Binance price in the period until 04:59 UTC, Jan 1, at or below 60,000 USDT.");
  assert.equal(M.readLine({ ...PRISM, observation: "average_window", observation_time_utc: "2026-12-18T08:00:00Z" }), "an average of Chainlink prices ending at 08:00 UTC, Dec 18, at or above 60,000 USD.");
  assert.equal(M.readLine({ ...PRISM, quote_currency: "USDT" }), "one Chainlink price at 18:00 UTC, Dec 16, at or above 60,000 USDT.");
});

test("25-2c: nothing usable, or no read: null (the caller falls back to the clause)", () => {
  assert.equal(M.readLine(null), null);
  assert.equal(M.readLine(undefined), null);
  assert.equal(M.readLine({ observation: "other", data_source: "other", comparison: "other", threshold: null, observation_time_utc: null, reference_period: null }), null);
  assert.equal(M.readLine({ observation: "single_reading", observation_time_utc: "not a time" }), "one price.");
});

const ROWS = [
  { ref: "deribit|BTC-18DEC26-60000-C@2026-12-16T18:00Z|", match: "ADJUSTABLE", clause: "c", clause_kind: "code-made line", venue_read: PRISM, ref_read: { ...PRISM, data_source: "deribit_index" } },
  { ref: "polymarket|will-bitcoin-dip-to-60k-in-december-2026|", match: "DIFFERENT", clause: "any Binance 1 minute candle", clause_kind: "best-match quote", venue_read: PRISM, ref_read: DIP },
];

test("25-2c: step 1 lines: the venue read; a rejected reference adds its read with the match class and its name", () => {
  const rejected = M.aiReadLines({ k: "refuse", m: "m1", mc: "DIFFERENT", rj: ["polymarket:698a764a9523"], cl: "x" }, ROWS);
  assert.deepEqual(rejected, [
    { label: "AI read:", text: "one Chainlink price at 18:00 UTC, Dec 16, at or above 60,000 USD." },
    { label: "AI read:", text: "any Binance price in the period, at or below 60,000 USD: different event (Polymarket: Will bitcoin dip to 60k in december 2026)." },
  ]);
  const plain = M.aiReadLines({ k: "quote", m: "m1", mc: "ADJUSTABLE", ref: ["deribit:abc"], cl: "x" }, ROWS);
  assert.deepEqual(plain, [{ label: "AI read:", text: "one Chainlink price at 18:00 UTC, Dec 16, at or above 60,000 USD." }]); // no rejected reference: only the venue read
});

test("25-2c: no stored read: the stored clause, labelled by what it is; a quote only when /rules says it is a quote", () => {
  const noReads = ROWS.map((r) => ({ ...r, venue_read: null, ref_read: null }));
  const l = M.aiReadLines({ k: "refuse", m: "m1", mc: "DIFFERENT", rj: ["polymarket:698a764a9523"], cl: "ignored here" }, noReads);
  assert.deepEqual(l, [{ label: "AI read (quote):", text: "any Binance 1 minute candle: different event (Polymarket: Will bitcoin dip to 60k in december 2026)." }]);
  const code = M.aiReadLines({ k: "refuse", m: "m1", mc: "DIFFERENT", rj: ["x"] }, [{ ...noReads[1], clause: "observation single_reading vs any_time_in_period", clause_kind: "code-made line" }]);
  assert.deepEqual(code, [{ label: "Rule check:", text: "observation single_reading vs any_time_in_period: different event (Polymarket: Will bitcoin dip to 60k in december 2026)." }]);
});

test("25-2c: /rules not available: only the record's own clause, labelled Rule check (the record cannot say if it is a quote)", () => {
  assert.deepEqual(M.aiReadLines({ k: "refuse", m: "m1", cl: "Close on Dec 16 vs touch any time in December" }, null), [{ label: "Rule check:", text: "Close on Dec 16 vs touch any time in December" }]);
  assert.deepEqual(M.aiReadLines({ k: "quote", m: "m1" }, null), []);
  assert.deepEqual(M.aiReadLines({ k: "refuse", m: "m1", cl: "a..." }, []), [{ label: "Rule check:", text: "a (cut preview)" }]);
});

// --- drawn ---
const rec = { k: "refuse", m: "m1", ri: "r1", t: "2026-12-05T14:00:00Z", mc: "DIFFERENT", rj: ["polymarket:698a764a9523"], cl: "x", code: "different" };
const ctxWith = (fetchFn, market = "m1") => ({ cfg: { MODE: "PAPER", API_BASE_URL: "http://agent" }, fetchFn, data: { rows: [], status: null, starting: false }, market });
const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };
const aiText = (el) => { let t = ""; walk(el, (n) => { if (n.attrs?.["data-ai-read"] !== undefined) t = textOf(n); }); return t; };

test("25-2c: the pipeline block shows the lines once /rules answers, and asks /rules/<market> once", async () => {
  V.resetRulesCache();
  const urls = [];
  const fetchFn = async (u) => { urls.push(u); return { ok: true, status: 200, json: async () => ROWS }; };
  const el = V.pipelineBlock(rec, 7, ctxWith(fetchFn));
  assert.equal(aiText(el), ""); // nothing invented while waiting
  await settle();
  assert.match(aiText(el), /^AI read:one Chainlink price at 18:00 UTC, Dec 16, at or above 60,000 USD\.AI read:any Binance price in the period/);
  const again = V.pipelineBlock(rec, 7, ctxWith(fetchFn)); // the next redraw shows the held answer at once
  assert.match(aiText(again), /^AI read:one Chainlink price/);
  assert.deepEqual([...new Set(urls)], ["http://agent/rules/m1"]);
});

test("25-2c: /rules fails: the record's own clause shows as Rule check, no crash", async () => {
  V.resetRulesCache();
  const el = V.pipelineBlock(rec, 7, ctxWith(async () => { throw new Error("down"); }));
  await settle();
  assert.equal(aiText(el), "Rule check:x");
});

test("25-2c: a redraw while /rules is still on its way: the new block gets the lines too, not only the first one", async () => {
  V.resetRulesCache();
  let release;
  const gate = new Promise((r) => { release = r; });
  const fetchFn = async () => { await gate; return { ok: true, status: 200, json: async () => ROWS }; };
  const first = V.pipelineBlock(rec, 7, ctxWith(fetchFn));
  const second = V.pipelineBlock(rec, 7, ctxWith(fetchFn)); // a poll redraws the page before the answer arrives
  release();
  await settle();
  assert.match(aiText(first), /^AI read:one Chainlink price/);
  assert.match(aiText(second), /^AI read:one Chainlink price/);
});

// --- do the rules still match the record? (record `rh`: first 8 hex of the venue text hash, then of each reference text hash) ---
const SUFFIX = " (rules changed since this record; current read)";
const HROWS = [
  { ...ROWS[0], venue_hash8: "437a0fc3", ref_hash8: "aaaa1111" },
  { ...ROWS[1], venue_hash8: "437a0fc3", ref_hash8: "54d06fa6" },
];
const hrec = (rh, extra = {}) => ({ k: "refuse", m: "m1", mc: "DIFFERENT", rj: ["polymarket:698a764a9523"], rh, ...extra });

test("25-2c: the hashes match the record's rh: no suffix on any line", () => {
  const l = M.aiReadLines(hrec(["437a0fc3", "54d06fa6"]), HROWS);
  assert.equal(l.length, 2);
  for (const x of l) assert.equal(x.text.includes("rules changed"), false, x.text);
});

test("25-2c: the venue hash differs from rh[0]: the venue line carries the suffix, the reference line does not", () => {
  const l = M.aiReadLines(hrec(["deadbeef", "54d06fa6"]), HROWS);
  assert.ok(l[0].text.endsWith(SUFFIX), l[0].text);
  assert.equal(l[1].text.includes("rules changed"), false);
});

test("25-2c: the reference hash is not among the record's reference hashes: that line carries the suffix", () => {
  const l = M.aiReadLines(hrec(["437a0fc3", "11112222"]), HROWS);
  assert.equal(l[0].text.includes("rules changed"), false);
  assert.ok(l[1].text.endsWith(`${SUFFIX}`), l[1].text);
  assert.match(l[1].text, /different event \(Polymarket: Will bitcoin dip to 60k in december 2026\)\. \(rules changed since this record; current read\)$/);
});

test("25-2c: a clause fallback line gets the suffix too; no rh on the record, or no prefix in the row: no claim, no suffix", () => {
  const noReads = HROWS.map((r) => ({ ...r, venue_read: null, ref_read: null }));
  const l = M.aiReadLines(hrec(["437a0fc3", "11112222"]), noReads);
  assert.ok(l[0].text.endsWith(SUFFIX), l[0].text);
  assert.equal(M.aiReadLines({ k: "refuse", m: "m1", rj: ["x"] }, HROWS).some((x) => x.text.includes("rules changed")), false); // the record has no rh
  assert.equal(M.aiReadLines(hrec(["deadbeef", "11112222"]), ROWS).some((x) => x.text.includes("rules changed")), false); // the rows have no prefixes (older agent)
});
