// Ticket 25 item 8: the Markets tab lists one card per market: question, venue best bid and ask, our bid and ask, fair price,
// the rule read with its references, the last decision. Real fields only: nothing is shown that no field holds.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rows = [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", f: 40, u: 2, b: 38, a: 42, mc: "ADJUSTABLE", ref: ["deribit|BTC-18DEC26-60000-C|60000"], rj: ["polymarket|will-bitcoin-dip-to-60k|"] } },
  { seq: 3, rec: { k: "hold", m: "mB", ri: "r1", t: "2026-12-05T14:00:30Z", code: "would_cross" } },
];
const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:40Z", markets: [
  { market: "mA", title: "Will Bitcoin (BTC) be at or above $60,000?", best_bid: 400000, best_ask: 450000, fair: 0.4, u: 0.02, our_bid: 380000, our_ask: 420000, foreign: [] },
  { market: "mB", title: "Will HBAR be at or above $0.30?", best_bid: 250000, best_ask: null, fair: null, u: null, foreign: [] },
] };
const ctx = () => { const run = M.splitRun(rows); return { cfg: { MODE: "PAPER" }, data: { rows, status, starting: false }, run, rows: M.boardRows(status, run.decisions), selRec: null,
  recMissing: false, stale: { stale: false }, baseUrl: "https://x.test/board" }; };
const cards = (el) => { const out = []; walk(el, (n) => { if (n.className === "mkt-card") out.push(n); }); return out; };

test("25-8: one card per market with the question, venue and our prices, fair price and the last decision", () => {
  const cs = cards(V.renderLadders(ctx()));
  assert.equal(cs.length, 2);
  const a = textOf(cs[0]);
  assert.match(a, /Will Bitcoin \(BTC\) be at or above \$60,000\?/);
  assert.match(a, /Prism best buy offer\s*40c/); assert.match(a, /Prism best sell offer\s*45c/);
  assert.match(a, /Our bid\s*38c/); assert.match(a, /Our ask\s*42c/);
  assert.match(a, /Fair price\s*40c/); assert.match(a, /give or take 2c/);
  assert.match(a, /QUOTE/);
});

test("25-8: the rule read names the match class, the used reference and the rejected one", () => {
  const a = textOf(cards(V.renderLadders(ctx()))[0]);
  assert.match(a, /Rule read\s*ADJUSTABLE/);
  assert.match(a, /Used: Deribit: BTC-18DEC26-60000-C/);
  assert.match(a, /Rejected: Polymarket: Will bitcoin dip to 60k/);
});

test("25-8: a missing value is 'none', never a made-up one; a market with no rule read says so", () => {
  const b = textOf(cards(V.renderLadders(ctx()))[1]);
  assert.match(b, /Prism best sell offer\s*none/);
  assert.match(b, /Our bid\s*none/);
  assert.match(b, /Fair price\s*none/);
  assert.match(b, /Rule read\s*none in the last record/);
});

test("25-8: each card still has its ladder, and a link to the last record", () => {
  const el = V.renderLadders(ctx());
  let ladders = 0, links = [];
  walk(el, (n) => { if (n.className === "ladder") ladders++; if (n.tag === "a" && /^#receipt=/.test(n.attrs.href ?? "")) links.push(n.attrs.href); });
  assert.equal(ladders, 2);
  assert.deepEqual(links.sort(), ["#receipt=2", "#receipt=3"]);
});

test("Markets cards are easy to read: ink labels in bold, larger values, a firm top rule", async () => {
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
  assert.match(css, /\.mkt-card dl\.kv dt\s*\{[^}]*color:\s*var\(--ink\)[^}]*font-weight:\s*700/);
  assert.match(css, /\.mkt-card dl\.kv dd\s*\{[^}]*font-size:\s*15\.5px/);
  assert.match(css, /\.mkt-card\s*\{[^}]*border-top:\s*3px solid var\(--ink\)/);
});

test("the market question in a ladder title is ink, bold and larger, not a grey side note", async () => {
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
  assert.match(css, /\.ladder h3 > \.small\s*\{[^}]*font-size:\s*15px[^}]*font-weight:\s*600[^}]*color:\s*var\(--ink\)/);
});
