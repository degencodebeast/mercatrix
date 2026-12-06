// Every cause tag the agent can write (CauseTag in src/mercatrix/domain.py) has a plain word on the board; a new tag fails here until it has one.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const { renderHeader } = await import("../js/header.mjs");

const src = readFileSync(new URL("../../src/mercatrix/domain.py", import.meta.url), "utf8");
const block = /CauseTag = Literal\[([\s\S]*?)\n\]/.exec(src)[1];
const tags = [...block.replace(/#.*$/gm, "").matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);

test("the CauseTag list is read from domain.py (23 or more tags, region_blocked among them)", () => {
  assert.ok(tags.length >= 23, tags.join(","));
  assert.ok(tags.includes("region_blocked") && tags.includes("venue_refused"));
});

test("drift: every CauseTag has a plain word, and no word is left for a tag that is gone", () => {
  for (const t of tags) assert.ok(typeof M.CAUSE_WORDS[t] === "string" && M.CAUSE_WORDS[t].length > 3, `${t} has no plain word`);
  for (const t of Object.keys(M.CAUSE_WORDS)) assert.ok(tags.includes(t), `${t} is not a CauseTag any more`);
});

test("region_blocked reads 'Prism is not available in this region'; a tag with no word (or none) is shown as it is", () => {
  assert.equal(M.causeWord("region_blocked"), "Prism is not available in this region");
  assert.equal(M.causeWord("none"), "none");
  assert.equal(M.causeWord("some_new_tag"), "some_new_tag");
  assert.equal(M.causeWord(undefined), "none");
});

test("no word hides a raw tag or a code name: plain letters, one sentence part", () => {
  for (const [t, w] of Object.entries(M.CAUSE_WORDS)) assert.ok(!/_/.test(w) && !/[.;]$/.test(w), `${t}: ${w}`);
});

test("the header and the feed's state rows show the plain word", () => {
  const status = { trading_state: "HALTED", at: "2026-12-05T14:00:05Z", cause: "region_blocked", markets: [] };
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } }, { seq: 2, rec: { k: "state", ri: "r1", t: "2026-12-05T14:00:00Z", to: "HALTED", cz: "region_blocked", why: "Prism refused 3 orders in a row because it is not available in this region" } }];
  const run = M.splitRun(rows);
  const ctx = { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows, count: 2, errors: [] }, run, rows: [], selRec: null, stale: { stale: false }, recMissing: false, nowMs: Date.parse("2026-12-05T14:00:10Z"), baseUrl: "x" };
  assert.match(textOf(renderHeader(ctx, "board", Date.parse("2026-12-05T14:00:05Z"), Date.parse("2026-12-05T14:00:10Z"))), /cause: Prism is not available in this region/);
  assert.match(textOf(V.renderFeed(ctx, "all")), /Trading state HALTED, cause: Prism is not available in this region/);
});
