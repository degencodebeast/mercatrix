// Design M6: the selected decision in two columns: label, flap, short title, "N more on this market" on the left; sentence, proof, record text (closed), steps on the right.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const T = "Will HBAR be at or above $0.30 on December 16, 2026?";
const rows = [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", f: 40, u: 2, b: 38, a: 42, code: "quote", why: "RAW F 40.0c u 2.0c delta 3.0c" } },
  { seq: 3, rec: { k: "hold", m: "mA", ri: "r1", t: "2026-12-05T14:00:10Z", f: 40, u: 2, code: "would_cross", why: "RAW would cross text" } },
  { seq: 4, rec: { k: "hold", m: "mB", ri: "r1", t: "2026-12-05T14:00:20Z", code: "no_fair_price", why: "RAW other market" } },
];
const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:21Z", markets: [{ market: "mA", title: T, best_bid: 400000, best_ask: null, fair: 0.4, u: 0.02, foreign: [] }, { market: "mB", title: "Will Bitcoin (BTC) be at or above $60,000 on December 16, 2026 at 18:00 UTC?", best_bid: null, best_ask: null, fair: null, u: null, foreign: [] }] };
const ctxFor = (seq, MODE = "PAPER") => { const run = M.splitRun(rows); return { cfg: { MODE }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions.find((d) => d.seq === seq), recMissing: false, stale: { stale: false }, baseUrl: "x" }; };
const decision = (ctx) => V.renderDecision(ctx);
const find = (el, pred) => { let hit = null; walk(el, (n) => { if (!hit && pred(n)) hit = n; }); return hit; };

test("M6: label 'Selected · TICKER · Record #N' (PAPER has no Hedera), flap, SHORT title, not the full question", () => {
  const el = decision(ctxFor(3));
  const t = textOf(el);
  assert.ok(t.includes("Selected · HBAR · Record #3"));
  assert.ok(!/Record #3 on Hedera/.test(t), "PAPER: no Hedera wording");
  assert.match(textOf(decision(ctxFor(3, "LIVE"))), /Record #3 on Hedera/);
  const title = find(el, (n) => n.className === "sel-title");
  assert.equal(textOf(title), "HBAR at or above USD 0.30 on December 16");
  assert.ok(!/Will |\?/.test(textOf(title)), "not the full market question");
  assert.equal(title.attrs.title, T, "the full question stays in the hover");
});

test("M6: shortLine from real titles", () => {
  assert.equal(M.shortLine("Will Bitcoin (BTC) be at or above $60,000 on December 16, 2026 at 18:00 UTC?"), "Bitcoin (BTC) at or above USD 60,000 on December 16");
  assert.equal(M.shortLine("Will HBAR be at or above $0.30 on December 16, 2026?"), "HBAR at or above USD 0.30 on December 16");
  assert.equal(M.shortLine(null), null);
  assert.equal(M.shortLine("Fed December decision"), "Fed December decision");
});

test("M6: 'N more on this market' counts the market's other records and links to them; none when it is the only record", () => {
  const el = decision(ctxFor(3));
  const a = find(el, (n) => n.className === "sel-more");
  assert.equal(textOf(a), "1 more on this market");
  assert.equal(a.attrs.href, "#receipts=mA");
  assert.equal(find(decision(ctxFor(4)), (n) => n.className === "sel-more"), null, "market mB has one record");
});

test("M6: the raw record text is not visible by default but reachable behind a closed 'record text' disclosure", () => {
  const el = decision(ctxFor(3));
  const d = find(el, (n) => n.tag === "details");
  assert.ok(d && d.attrs.open === undefined, "closed by default");
  assert.match(textOf(d.children[0]), /record text/);
  assert.ok(textOf(d).includes("RAW would cross text"));
  const visible = [];
  walk(el, (n) => { if (n.tag === "p" || n.className === "why") visible.push(textOf(n)); });
  assert.ok(!visible.some((v) => v.includes("RAW would cross text")), "the raw text is in no open paragraph");
  assert.ok(!/Record text:/.test(textOf(el)), "no open 'Record text:' line");
});

test("M6: the right column holds the sentence, the proof line and the steps; the left holds label, flap, title, link", () => {
  const el = decision(ctxFor(3));
  const left = find(el, (n) => n.className === "sel-left"), right = find(el, (n) => n.className === "sel-right");
  assert.ok(textOf(left).includes("Selected") && textOf(left).includes("HBAR at or above"));
  assert.ok(find(right, (n) => n.className === "why") && find(right, (n) => n.className === "proof small") && find(right, (n) => n.className === "pipe"));
  const proof = find(right, (n) => n.className === "proof small");
  assert.equal(proof.children[0], "decided 14:00:10 UTC"); // (the fake DOM keeps appended strings as they are)
});

test("M6: two columns at 1440, stacked at 390", () => {
  assert.match(/\.sel-grid\s*\{([^}]*)\}/.exec(css)[1], /grid-template-columns:\s*250px minmax\(0, 1fr\)/);
  assert.match(css, /@media \(max-width: 639px\) \{ \.sel-grid \{ grid-template-columns: minmax\(0, 1fr\)/);
});

test("M6: #receipts=<market> lists only that market's records", () => {
  assert.equal(M.parseHash("#receipts=mA").view, "receipts");
  assert.equal(M.parseHash("#receipts=mA").arg, "mA");
  assert.equal(M.parseHash("#receipts").arg, null);
  const base = ctxFor(3);
  const one = V.renderReceiptsList({ ...base, receiptsMarket: "mA" });
  const seqs = []; walk(one, (n) => { if (n.tag === "tr" && n.attrs?.["data-seq"]) seqs.push(n.attrs["data-seq"]); });
  assert.deepEqual(seqs.sort(), ["2", "3"]);
  assert.match(textOf(one), /Receipts · HBAR/);
  const all = []; walk(V.renderReceiptsList(base), (n) => { if (n.tag === "tr" && n.attrs?.["data-seq"]) all.push(n.attrs["data-seq"]); });
  assert.deepEqual(all.sort(), ["2", "3", "4"]);
});

test("M6: the sentence names the market by its short line, not the whole question", () => {
  const t = textOf(find(decision(ctxFor(3)), (n) => n.className === "why"));
  assert.ok(t.includes("“HBAR at or above USD 0.30 on December 16”"), t);
  assert.ok(!t.includes("Will HBAR"), t);
});

test("M6 fix: shortLine drops only the known tail (', <year>' or ', <year> at HH:MM UTC' at the very end); a condition after the year keeps the title", () => {
  assert.equal(M.shortLine("Will HBAR be at or above $0.30 on December 16, 2026?"), "HBAR at or above USD 0.30 on December 16");
  assert.equal(M.shortLine("Will Bitcoin (BTC) be at or above $60,000 on December 16, 2026 at 18:00 UTC?"), "Bitcoin (BTC) at or above USD 60,000 on December 16");
  assert.equal(M.shortLine("Will BTC be at or above $60,000 on December 16, 2026 at 12:00 UTC and below $70,000 at 18:00 UTC?"), "BTC at or above USD 60,000 on December 16, 2026 at 12:00 UTC and below USD 70,000 at 18:00 UTC", "the condition survives");
  assert.equal(M.shortLine("Will BTC be above $60,000 on December 16, 2026, or higher?"), "BTC above USD 60,000 on December 16, 2026, or higher", "', or higher' survives");
  assert.equal(M.shortLine("Will Bitcoin be above $60,000 on December 16, 2026 at 18:00:30 UTC?"), "Bitcoin above USD 60,000 on December 16");
});

test("M6 fix: '#receipts=' with an empty value means no filter (all markets)", () => {
  assert.equal(M.parseHash("#receipts=").arg, null);
  assert.equal(M.parseHash("#receipts=").view, "receipts");
  assert.equal(M.parseHash("#rules=").arg, null);
});

test("shortLine fix: a trailing number that is not 'day, year' keeps its digits", () => {
  assert.equal(M.shortLine("Will ETH be above $3500?"), "ETH above USD 3500");
  assert.equal(M.shortLine("Will the S&P 500 close above 5000?"), "the S&P 500 close above 5000");
  assert.equal(M.shortLine("Will HBAR reach $1.2000?"), "HBAR reach USD 1.2000");
  assert.equal(M.shortLine("Will BTC be above $60,000 by 2030?"), "BTC above USD 60,000 by 2030");
  assert.equal(M.shortLine("Will BTC be above $60,000 in 2026?"), "BTC above USD 60,000 in 2026");
  assert.equal(M.shortLine("Will SaucerSwap cumulative trading volume be at least $7 billion at the end of November 2026?"), "SaucerSwap cumulative trading volume at least USD 7 billion at the end of November 2026");
  assert.equal(M.shortLine("Will BTC be at or above $75,000 on November 27, 2026, at 18:00:00 UTC?"), "BTC at or above USD 75,000 on November 27");
  assert.equal(M.shortLine("Will HBAR be at or above $0.05 on December 16, 2026 at 18:00 UTC?"), "HBAR at or above USD 0.05 on December 16");
});

const REAL_TITLES = [
  "Will Bitcoin (BTC) be at or above $60,000 on December 16, 2026 at 18:00 UTC?", "Will Bitcoin dip to $60,000 in December?", "Will Bitcoin dip to 60k in December?", "Will Bitcoin go UP in the next 5 minutes?",
  "Will BTC be at or above $75,000 on November 27, 2026, at 18:00:00 UTC?", "Will DOVU be at or above $0.001 on November 23, 2026, at 00:00:00 UTC?", "Will HBAR be at or above $0.05 on December 16, 2026 at 18:00 UTC?",
  "Will HBAR be at or above $0.08 on November 27, 2026, at 18:00:00 UTC?", "Will SAUCE be at or above $0.009 on December 16, 2026 at 18:00 UTC?", "Will SAUCE be at or above $0.01 on November 27, 2026, at 18:00:00 UTC?",
  "Will SaucerSwap cumulative trading volume be at least $7 billion at the end of November 2026?", "Will SaucerSwap reported TVL exceed $30 million on November 30, 2026, at 18:00:00 UTC?",
  "Will the Federal Reserve change its target interest rate at the December 2026 FOMC meeting?", "Will the Federal Reserve Cut rates by >25bps at their December 2026 meeting?", "Will the Federal Reserve Cut rates by 25bps at their December 2026 meeting?",
  "Will the Federal Reserve Hike rates by >25bps at their December 2026 meeting?", "Will the Federal Reserve Hike rates by 0bps at their December 2026 meeting?", "Will the Federal Reserve Hike rates by 25bps at their December 2026 meeting?",
  "Will the price of Bitcoin be above $60,000 on December 11?", "Will the price of Bitcoin be above $60,000 on December 16?", "Will the U.S. unemployment rate be at or above 4.2% for November 2026?",
  "Will the unemployment rate (U-3) be above 4.1% in November?", "Will there be no change in Fed interest rates after the December 2026 meeting?",
];

test("shortLine fix: the real market titles change only by the plain edits (Will, be/is, ?, USD) and the 'day, year [at HH:MM UTC]' tail", () => {
  for (const t of REAL_TITLES) {
    let want = t.replace(/\?$/, "").replace(/^Will\s+/i, "").replace(/\s+(be|is)\s+/i, " ").replace(/\$(\d)/g, "USD $1");
    want = want.replace(/(?<=\b\d{1,2}),\s*\d{4}(,?\s+at\s+\d{1,2}:\d{2}(:\d{2})?\s*UTC)?$/, "");
    assert.equal(M.shortLine(t), want, t);
    // no digit group of the title is lost except the year of a "day, year" tail
    const digits = (s) => (s.match(/\d+/g) ?? []).join(",");
    const dayYear = /\b\d{1,2},\s*\d{4}/.test(t);
    if (!dayYear) assert.equal(digits(M.shortLine(t)), digits(t), `${t}: a number was lost`);
  }
  assert.equal(REAL_TITLES.length, 23, "the real titles found in the records and notes");
});

test("route fix: /receipts/<seq> takes exactly one segment (Vercel serves one)", () => {
  assert.equal(M.parseLocation("/receipts/3708", "").card, 3708);
  assert.equal(M.parseLocation("/receipts/3708/x", "").card, undefined);
  assert.equal(M.parseLocation("/receipts/3708/x", "").view, "receipts");
});
