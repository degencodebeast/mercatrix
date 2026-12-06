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
  assert.match(t, /Must not be taken at once\s*held: ask/);
  assert.match(t, /Prices Prism allows, 5c to 95c\s*bid 39c inside/);
  assert.match(t, /Most it may hold per market\s*under USD 1\.00/);
  assert.match(t, /Money in use\s*USD 2\.50 of 4\.00/);
  assert.match(t, /Loss limit per day\s*USD 0\.75 lost of 3\.00/);
  assert.match(t, /status 8 s old/);
  const other = textOf(receipt(2, { st: status({ capital_used_usd: 0.1 + 0.2, loss_today_usd: 1 / 3 }), cfg: { ...CFG, cap: 9, inv: 2.5, dls: 7 } }));
  for (const w of ["USD 0.30 of 9.00", "USD 0.33 lost of 7.00", "under USD 2.50"]) assert.ok(other.includes(w), w);
  const rowsOf = M.safetyRows({ k: "hold", code: "would_cross" }, CFG, status());
  assert.deepEqual(rowsOf.map((r) => r.mark), ["held", "ok", "limit", "ok", "ok"]);
  assert.equal(M.safetyRows({ k: "quote" }, CFG, status({ capital_used_usd: 5 })).find((r) => r.label === "Money in use").mark, "over");
});

test("M10: a value the sources lack leaves its number out (no status, a negative, a missing config limit); the band row is the venue's own rule", () => {
  const none = textOf(receipt(4, { st: null }));
  assert.match(none, /Money in use\s*limit USD 4\.00/);
  assert.ok(!/status \d+ s old/.test(none) && !/lost of/.test(none));
  const neg = M.safetyRows({ k: "quote" }, CFG, status({ capital_used_usd: -1, loss_today_usd: -2 }));
  assert.deepEqual(neg.filter((r) => /Money|Loss/.test(r.label)).map((r) => r.mark), ["limit", "limit"], "a negative amount leaves the number out");
  assert.deepEqual(M.safetyRows({ k: "quote" }, { mode: "PAPER" }, status()).map((r) => r.label), ["Must not be taken at once", "Prices Prism allows, 5c to 95c"], "the two record checks need no config limit");
  assert.match(textOf(receipt(4, { cfg: { mode: "PAPER" } })), /No limits in the config record/);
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

// ---- M10 review fixes ----
const dtList = (el) => { const out = []; walk(el, (n) => { if (n.tag === "dt") out.push(textOf(n)); }); return out; };

test("M10 fix: 'Log code' is a row in Rules and price; the raw why is behind the closed 'record text' disclosure, never printed open", () => {
  const el = receipt(3);
  assert.ok(dtList(el).includes("Log code"));
  assert.ok(!/Log code: would_cross\./.test(textOf(el)), "no open 'Log code: ... raw why' line");
  const d = find(el, (n) => n.tag === "details");
  assert.ok(d && d.attrs.open === undefined);
  assert.match(textOf(d.children[0]), /record text/);
  assert.ok(textOf(d).includes("ask 9.5c would cross a resting bid"));
  const open = []; walk(el, (n) => { if (n.tag === "p") open.push(textOf(n)); });
  assert.ok(!open.some((x) => x.includes("ask 9.5c would cross")), "the raw text is in no open paragraph");
});

test("M10 fix: Rules and price lists the plain rows first (Same event?, Fair price, Our bid/ask, Reason, Log code), then the technical rows; nothing dropped", () => {
  const dts = dtList(receipt(2));
  const order = ["Same event?", "Fair price", "Our bid", "Reason", "Log code", "Match class", "Clause", "References used", "Rejected", "Rule text hashes", "AI check"];
  const miss = order.filter((k) => k !== "Same event?" && k !== "Our bid" && k !== "Reason" && !dts.includes(k));
  assert.deepEqual(miss, []);
  const idx = (k) => dts.indexOf(k);
  assert.ok(idx("Fair price") < idx("Log code") && idx("Log code") < idx("Match class") && idx("Match class") < idx("AI check"), dts.join("|"));
  const withMc = receipt(2, { cfg: CFG }); // a record with a match class: Same event? first, in plain words
  const rs = rows(); rs[1].rec.mc = "ADJUSTABLE"; rs[1].rec.a = 41; rs[1].rec.code = "would_cross";
  const run = M.splitRun(rs);
  const c = { cfg: { MODE: "PAPER" }, data: { status: status(), rows: rs }, run, rows: [], selRec: run.decisions.find((x) => x.seq === 2), nowMs: 0 };
  const t = textOf(V.renderReceipt(c, { detailOnly: true }));
  assert.match(t, /Same event\?\s*Same event, price adjusted/);
  assert.match(t, /Our bid\s*39c/); assert.match(t, /Our ask\s*41c/);
  assert.match(t, /Reason\s*Our price would cross an order that already rests on the venue/);
});

test("M10 fix: a row under Safety checks says which order of ours stays from an earlier record: 'Bid  39c stays, waiting since 14:00 (#2)'", () => {
  const t = textOf(receipt(3)); // record #3 is a hold; the quote of #2 placed bid 39c
  assert.match(t, /Bid\s*39c stays, waiting since 14:00 \(#2\)/);
  assert.ok(!/Ask\s*\d+c stays/.test(t), "the ask side has no standing order, so no row");
  assert.ok(!/stays, waiting/.test(textOf(receipt(2))), "the record that placed the order has no 'stays' row");
});

test("M10 fix: step 4 is 'held' only for the safety-check codes (would_cross, outside_tick_band, bad_tick, resume_wait, live_order_cancel)", () => {
  const four = (code) => M.pipelineFor({ k: "hold", code }, 1)[3];
  for (const code of ["would_cross", "outside_tick_band", "bad_tick", "resume_wait", "live_order_cancel"]) assert.equal(four(code).status, "held", code);
  for (const code of ["resting", "repricing", "cancel_pending", "still_stale"]) { assert.notEqual(four(code).status, "held", code); assert.ok(M.pipelineFor({ k: "hold", code }, 1).every((c) => c.status !== "held"), code); }
  assert.equal(M.pipelineFor({ k: "hold", code: "no_fair_price" }, 1)[2].status, "held", "other stop steps keep their place");
});

test("standalone: a receipt opened alone (no Selected block) is the full card: sentence, proof line, steps, AI read slot; the board keeps the split with no duplicate", () => {
  const full = V.renderReceipt(ctxFor(3), { detailOnly: false });
  const t = textOf(full);
  assert.ok(find(full, (n) => n.className === "rc-why"), "the sentence");
  assert.ok(find(full, (n) => n.className === "proof small"), "the proof line");
  assert.ok(find(full, (n) => n.className === "pipe") && /Steps/.test(t), "the steps");
  assert.ok(find(full, (n) => n.className === "ai-read"), "the AI read slot");
  const detail = receipt(3);
  assert.equal(find(detail, (n) => n.className === "rc-why"), null, "on the board the card holds no sentence");
  assert.equal(find(detail, (n) => n.className === "pipe"), null, "and no steps (the Selected block has them)");
  assert.equal(find(detail, (n) => n.className === "proof small"), null);
  assert.match(textOf(detail), /Open this receipt alone/);
});

test("standalone: #receipts=<seq> and /receipts/<seq> open one receipt; #receipts=<market> still filters", () => {
  assert.equal(M.parseHash("#receipts=698").card, 698);
  assert.equal(M.parseHash("#receipts=698").view, "receipts");
  assert.equal(M.parseHash("#receipts=mA").card, undefined);
  assert.equal(M.parseHash("#receipts=mA").arg, "mA");
  assert.equal(M.parseLocation("/receipts/12", "").card, 12);
  assert.equal(M.parseLocation("/receipts", "").card, undefined);
  const vercel = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  assert.ok(vercel.rewrites.some((w) => w.source === "/receipts/:seq" && w.destination === "/board"));
});

test("M10 rows: 'Must not be taken at once' passes unless the record is a would_cross hold, with the record's own price; values only from the record", () => {
  const row = (rec) => M.safetyRows(rec, CFG, status()).find((r) => r.label === "Must not be taken at once");
  assert.deepEqual([row({ k: "quote", b: 38, code: "quote" }).mark, row({ k: "quote", b: 38, code: "quote" }).res], ["ok", "passed"]);
  const wc = row({ k: "hold", code: "would_cross", a: 9.5, why: "x; ask held: would_cross" });
  assert.deepEqual([wc.mark, wc.res], ["held", "held: ask 9.5c"]);
  assert.equal(row({ k: "hold", code: "would_cross" }).res, "held: order", "a whole-pair hold with no side and no price says only that");
  assert.equal(row({ k: "quote", b: 39, code: "one_sided_would_cross", why: "x; ask held: would_cross" }).res, "held: ask", "the held side's price is not on the record: none is invented");
  assert.equal(row({ k: "hold", code: "bad_tick" }).mark, "ok", "another check held it: this one passed");
});

test("M10 rows: 'Prices Prism allows, 5c to 95c' uses the shared constant; held only for outside_tick_band; numbers are the record's", () => {
  const row = (rec) => M.safetyRows(rec, CFG, status()).find((r) => /^Prices Prism allows/.test(r.label));
  assert.equal(row({ k: "quote" }).label, `Prices Prism allows, ${M.TICK_BAND[0]}c to ${M.TICK_BAND[1]}c`);
  assert.deepEqual([row({ k: "quote", b: 38, a: 42 }).mark, row({ k: "quote", b: 38, a: 42 }).res], ["ok", "bid 38c, ask 42c inside"]);
  assert.equal(row({ k: "quote", a: 9.5 }).res, "ask 9.5c inside");
  assert.equal(row({ k: "hold", code: "resting" }).res, "no price in this record", "reached step 4, a record with no price: it says so, not a bare passed");
  assert.equal(row({ k: "hold", code: "no_fair_price" }).res, "not reached", "stopped before the safety step");
  const held = row({ k: "hold", code: "outside_tick_band", f: 3, why: "x; bid held: outside_tick_band" });
  assert.deepEqual([held.mark, held.res], ["held", "held: fair 3c is outside"]);
  assert.equal(row({ k: "hold", code: "outside_tick_band" }).res, "held");
  const bad = row({ k: "quote", b: 2, code: "quote" });
  assert.deepEqual([bad.mark, bad.res], ["over", "outside: bid 2c"], "a price outside the band on a record that was not held is shown as outside, not passed");
  assert.equal(M.safetyRows({ k: "hold", code: "would_cross" }, CFG, status()).filter((r) => r.mark === "held").length, 1, "one held row, not two");
  assert.equal(M.safetyRows({ k: "hold", code: "bad_tick" }, CFG, status())[0].label, "Price grid", "another step-4 check keeps its own held row");
});

test("M10 rows: in the receipt the five rows read in the design's order", () => {
  const t = textOf(receipt(2));
  const order = ["Must not be taken at once", "Prices Prism allows, 5c to 95c", "Most it may hold per market", "Money in use", "Loss limit per day"].map((k) => t.indexOf(k));
  assert.ok(order.every((i) => i >= 0) && order.every((i, k) => k === 0 || i > order[k - 1]), order.join(","));
});

test("M10 rows: a decision that stopped before the safety step says 'not reached' on both check rows, as the Steps panel says for step 4", () => {
  const two = (rec) => M.safetyRows(rec, CFG, status()).filter((r) => r.label === "Must not be taken at once" || /^Prices Prism allows/.test(r.label));
  const cases = {
    "a Seed hold": { k: "hold", code: "venue_seed" },
    "no fair price": { k: "hold", code: "no_fair_price" },
    "a Refuse": { k: "refuse", mc: "DIFFERENT" },
    "a Pull": { k: "pull", code: "stale_reference" },
    "a veto at the AI check": { k: "hold", code: "veto_hold" },
  };
  for (const [name, rec] of Object.entries(cases)) {
    const status4 = M.pipelineFor(rec, 1)[3].status;
    const rows = two(rec);
    assert.equal(rows.length, 2, name);
    if (status4 === "notreached") {
      for (const r of rows) assert.deepEqual([r.mark, r.res], ["limit", "not reached"], `${name}: ${r.label}`);
    } else {
      for (const r of rows) assert.notEqual(r.res, "not reached", `${name} reached step 4 in the Steps panel, so the row is not 'not reached'`);
    }
  }
  assert.equal(M.pipelineFor(cases["a Seed hold"], 1)[3].status, "notreached", "the case list really covers stops before step 4");
  assert.equal(M.pipelineFor(cases["a Refuse"], 1)[3].status, "notreached");
  assert.equal(M.pipelineFor(cases["a Pull"], 1)[3].status, "tripped", "a Pull trips the safety step itself: its rows are not 'not reached'");
  // a decision that reached the step keeps its passed or held rows
  assert.deepEqual(two({ k: "quote", b: 38, code: "quote" }).map((r) => r.mark), ["ok", "ok"]);
  assert.deepEqual(two({ k: "hold", code: "would_cross" }).map((r) => r.mark), ["held", "ok"]);
  assert.match(textOf(V.renderReceipt(ctxFor(3), { detailOnly: true })), /Must not be taken at once\s*held/);
});
