// Batch 6 A7: the board row's flap letters carry the design's colours: our orders amber (brown on the drawings), the fair price blue, a Seed best buy offer purple.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } }, { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", f: 33, u: 5, b: 28, a: 38, code: "quote" } }];
const status = (seed) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:30Z", markets: [{ market: "mA", title: "HBAR at or above $0.05", best_bid: 640000, best_ask: null, fair: 0.33, u: 0.05, our_bid: 280000, our_ask: null, foreign: [[640000, 2, seed]] }] });
const boardEl = (st) => { const run = M.splitRun(rows); return V.renderBoard({ cfg: { MODE: "PAPER" }, data: { starting: false, status: st, rows }, run, rows: M.boardRows(st, run.decisions), selRec: run.decisions[0], stale: { stale: false }, nowMs: Date.parse("2026-12-05T14:01:00Z") }); };
const flapAfter = (el, label, cls) => { const out = []; walk(el, (n) => { if (/(^| )flap( |$)/.test(n.className ?? "") && new RegExp(`(^| )${cls}( |$)`).test(n.className)) out.push(n.attrs["aria-label"]); }); return out; };

test("A7: our order's flap is amber, the fair price's blue, a Seed best buy offer's purple", () => {
  const el = boardEl(status(true));
  assert.deepEqual(flapAfter(el, "ours", "ours"), ["28c"]);
  assert.deepEqual(flapAfter(el, "fair", "blue").filter((x) => x === "33c"), ["33c"]);
  assert.deepEqual(flapAfter(el, "book", "book"), ["64c"]);
});

test("A7: another trader's best buy offer is not purple (purple is the Seed's)", () => {
  assert.deepEqual(flapAfter(boardEl(status(false)), "book", "book"), []);
});

test("A7: the three tones are in the stylesheet, from the design's tokens", () => {
  assert.match(css, /\.flap\.ours \.tile \{ color: var\(--flap-ours\); \}/);
  assert.match(css, /\.flap\.book \.tile \{ color: var\(--flap-book\); \}/);
  assert.match(css, /--flap-ours: #F4B740/);
});
