// Ticket 31 copy pass: plain words from the merged unslop list. Strings only; every value still comes from records.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const src = (f) => readFileSync(new URL(`../js/${f}`, import.meta.url), "utf8");

const rec = { k: "quote", m: "mA", t: "2026-12-05T14:00:00Z", f: 40, u: 2, b: 38, a: 42, code: "quote" };
const ctx = (MODE) => ({ cfg: { MODE }, run: { decisions: [] }, rows: [] });

test("31 copy: step names, AI tag, header and step 7 per mode", () => {
  const paper = M.pipelineFor(rec, 1170, "PAPER");
  assert.deepEqual(paper.map((c) => c.step), ["Read the rules", "Same event?", "Fair price", "Safety check", "AI check", "Order", "Record"]);
  assert.deepEqual(paper.map((c) => c.tag), ["AI", "code", "code", "code", "AI", "code", "code"]);
  assert.equal(paper[6].result, "PAPER log #1170");
  const live = M.pipelineFor(rec, 1170, "LIVE");
  assert.equal(live[6].step, "Record on Hedera");
  assert.equal(live[6].result, "Hedera log (HCS) #1170");
  const paperText = textOf(V.pipelineBlock(rec, 1170, null));
  assert.match(paperText, /Steps/);
  assert.match(paperText, /AI: ran on the language model\. Code: fixed rules\./);
  assert.ok(!/HCS|LLM/.test(paperText), "no HCS or LLM wording in PAPER");
});

test("31 copy: board headers and key", () => {
  const text = textOf(V.renderBoard({ ...ctx("PAPER"), data: { starting: false, status: null, rows: [] }, stale: { stale: false }, selRec: null }));
  for (const w of ["BEST BUY OFFER", "OUR ORDERS", "RECORD", "TX", "transaction link (LIVE only)", "order (signed)", "record in the PAPER log"]) assert.ok(text.includes(w), w);
  assert.ok(!/VENUE BID|OUR BID \/ ASK|HCS record|HEDERA TX|on Hedera|not on Hedera/.test(text), "no Hedera wording in the PAPER board head and key");
  const liveText = textOf(V.renderBoard({ ...ctx("LIVE"), cfg: { MODE: "LIVE" }, data: { starting: false, status: null, rows: [] }, stale: { stale: false }, selRec: null }));
  for (const w of ["HEDERA TX", "on Hedera (HashScan link)", "order (signed, not on Hedera)", "record on Hedera"]) assert.ok(liveText.includes(w), w);
});

test("31 copy: the pulled state reads Withdrawn, never Pulled or Canceled", () => {
  for (const f of ["views_board.mjs", "charts.mjs"]) assert.ok(!/"PULLED"|`PULLED /.test(src(f)), f);
  assert.ok(src("views_board.mjs").includes("WITHDRAWN") && src("charts.mjs").includes("WITHDRAWN"));
});

test("31 copy: home line by mode, no tags anywhere, judge try line, no spec id on Proof", () => {
  assert.ok(src("home.mjs").includes('`It prices Prism markets from bigger markets, places or refuses orders on its own, and records every decision ${live ? "on Hedera" : "in a PAPER log"}.`'));
  assert.ok(!/tokenPills|TOKENS|EXPERIMENTAL|NOT_PROVEN_EDGE/.test(src("home.mjs") + src("dom.mjs") + src("header.mjs") + src("footer.mjs")), "no tag text in the header, the home or the footer");
  assert.ok(src("views_panels.mjs").includes("This test cannot place orders."));
  assert.ok(!/R48\)/.test(src("views_panels.mjs").replace(/^\/\/.*$/gm, "")), "no (R48) on the page");
  assert.ok(!/\bLLM\b/.test(src("views_ask.mjs").split("\n").filter((l) => l.includes("ASK_LABEL =")).join("")));
});

test("31 copy: home with no record names step 7 by mode; the receipt section title by mode", () => {
  assert.ok(src("home.mjs").includes('i === 6 && !live ? "Record" : step'));
  const full = { k: "quote", m: "mA", t: "2026-12-05T14:00:00Z", f: 40, u: 2, b: 38, a: 42, code: "quote" };
  const receipt = (MODE) => textOf(V.renderReceipt({ cfg: { MODE }, run: { decisions: [] }, rows: [], data: { rows: [], status: null }, stale: { stale: false }, selRec: { seq: 2, rec: full } }));
  assert.match(receipt("PAPER"), /Recorded locally/);
  assert.ok(!/On Hedera and Prism/.test(receipt("PAPER")));
  assert.match(receipt("LIVE"), /On Hedera and Prism/);
});
