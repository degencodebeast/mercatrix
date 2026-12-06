// Design M10: the receipt card: a "held by a safety check" pill, columns RULES AND PRICE | SAFETY CHECKS | RECORDED (PAPER) or ON HEDERA AND PRISM (LIVE).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const CFG = { mode: "PAPER", cap: 4, unit: 1, inv: 1, sls: 2, dls: 3, tick: 10 };
const rows = (cfg = CFG) => [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z", ph: "a".repeat(64), cfg } },
  { seq: 2, rec: { k: "quote", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", f: 40, u: 2, b: 39, code: "one_sided_would_cross", why: "fair moved; ask held: would_cross" } },
  { seq: 3, rec: { k: "hold", m: "mA", ri: "r1", t: "2026-12-05T14:00:10Z", f: 40, u: 2, code: "would_cross", why: "ask 9.5c would cross a resting bid" } },
  { seq: 4, rec: { k: "quote", m: "mA", ri: "r1", t: "2026-12-05T14:00:20Z", f: 40, u: 2, b: 39, a: 41, code: "quote" } },
];
const status = (over = {}) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:30Z", capital_used_usd: 2.5, loss_today_usd: 0.75, markets: [], ...over });
const ctxFor = (seq, { MODE = "PAPER", st = status(), cfg = CFG } = {}) => { const rs = rows(cfg), run = M.splitRun(rs); return { cfg: { MODE, MIRROR_BASE_URL: "x" }, data: { starting: false, status: st, rows: rs }, run, rows: [], selRec: run.decisions.find((d) => d.seq === seq), nowMs: Date.parse("2026-12-05T14:00:38Z") }; };
const find = (el, pred) => { let hit = null; walk(el, (n) => { if (!hit && pred(n)) hit = n; }); return hit; };
const receipt = (seq, o, detailOnly = true) => V.renderReceipt(ctxFor(seq, o), { detailOnly });

test("M10: a held decision carries the pill 'A safety check stopped the ask'; a plain quote has no pill", () => {
  const pill = find(receipt(2), (n) => n.className === "rc-pill");
  assert.equal(textOf(pill), "A safety check stopped the ask");
  assert.equal(pill.attrs.title, M.plainReason({ code: "would_cross" }), "the plain reason in the hover");
  assert.equal(textOf(find(receipt(3), (n) => n.className === "rc-pill")), "A safety check held this decision");
  assert.equal(find(receipt(4), (n) => n.className === "rc-pill"), null);
});

test("M10: Rules and price | Safety checks, then Recorded locally (PAPER) or On Hedera and Prism (LIVE) below", () => {
  const t = textOf(receipt(2));
  assert.ok(t.indexOf("Rules and price") < t.indexOf("Safety checks") && t.indexOf("Safety checks") < t.indexOf("Recorded locally"));
  assert.ok(!/Order and review/.test(t), "its fields moved into the first column");
  assert.match(t, /Fair price/); assert.match(t, /AI check/);
  const live = textOf(receipt(2, { MODE: "LIVE" }));
  assert.match(live, /On Hedera and Prism/); assert.ok(!/Recorded locally/.test(live));
  assert.match(css, /\.rc-cols \{ display: grid; grid-template-columns: 1fr 1fr;/);
  assert.match(css, /@media \(max-width: 800px\) \{ \.rc-cols \{ grid-template-columns: 1fr; \}/);
});

test("M10: safety rows come from the config record and the newest status, rounded and labelled with the status age", () => {
  const t = textOf(receipt(2));
  assert.match(t, /Waiting orders only\s*held the ask/);
  assert.match(t, /Most it may hold per market\s*under USD 1\.00/);
  assert.match(t, /Money in use\s*USD 2\.50 of 4\.00/);
  assert.match(t, /Loss limit per day\s*USD 0\.75 lost of 3\.00/);
  assert.match(t, /status 8 s old/);
  const other = textOf(receipt(2, { st: status({ capital_used_usd: 0.1 + 0.2, loss_today_usd: 1 / 3 }), cfg: { ...CFG, cap: 9, inv: 2.5, dls: 7 } }));
  for (const w of ["USD 0.30 of 9.00", "USD 0.33 lost of 7.00", "under USD 2.50"]) assert.ok(other.includes(w), w);
  const rowsOf = M.safetyRows({ k: "hold", code: "would_cross" }, CFG, status());
  assert.deepEqual(rowsOf.map((r) => r.mark), ["held", "limit", "ok", "ok"]);
  assert.equal(M.safetyRows({ k: "quote" }, CFG, status({ capital_used_usd: 5 })).find((r) => r.label === "Money in use").mark, "over");
});

test("M10: a value the sources lack leaves its number out (no status, a negative, a missing config limit); no tick-band row", () => {
  const none = textOf(receipt(4, { st: null }));
  assert.match(none, /Money in use\s*limit USD 4\.00/);
  assert.ok(!/status \d+ s old/.test(none) && !/lost of/.test(none));
  const neg = M.safetyRows({ k: "quote" }, CFG, status({ capital_used_usd: -1, loss_today_usd: -2 }));
  assert.ok(neg.every((r) => r.mark === "limit" || r.label === "Most it may hold per market"));
  assert.deepEqual(M.safetyRows({ k: "quote" }, { mode: "PAPER" }, status()), []);
  assert.match(textOf(receipt(4, { cfg: { mode: "PAPER" } })), /No limits in the config record/);
  assert.ok(!/5c to 95c|Prices Prism allows/.test(textOf(receipt(2))), "the price band is a code constant, not read from data");
});

test("M10: the safety-check row of a held decision is the check named in plain words; other holds name none", () => {
  assert.equal(M.heldCheck({ k: "hold", code: "no_fair_price" }), null, "a fair-price hold is not a safety check");
  assert.equal(M.heldCheck({ k: "quote", why: "x; bid held: outside_tick_band" }).name, "Price band");
  assert.equal(M.heldCheck({ k: "quote", why: "x; bid held: outside_tick_band" }).banner, "A safety check stopped the bid");
});

test("M10: head as the design: short title, Record #N (on Hedera in LIVE), the record's own time with its date", () => {
  const head = find(receipt(2), (n) => n.className === "rc-head");
  const tt = textOf(head);
  assert.match(tt, /Record #2(?! on Hedera)/);
  assert.match(tt, /14:00:00 UTC, Dec 5/);
  assert.match(textOf(find(receipt(2, { MODE: "LIVE" }), (n) => n.className === "rc-head")), /Record #2 on Hedera/);
  assert.match(tt, /stopped by a safety check/);
  assert.equal(M.shortLine("Will HBAR be at or above $0.05 on December 16, 2026?"), "HBAR at or above USD 0.05 on December 16");
});
