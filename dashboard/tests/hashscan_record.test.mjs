// Hotfix 2: a record links to HashScan by its transaction (consensus time); the topic/message form is a dead page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const V = await import("../js/views_board.mjs");
const rows = [{ seq: 7, rec: { k: "quote" }, consensus: "1765000000.123456789" }, { seq: 8, rec: { k: "hold" } }];
const ctx = (MODE, MIRROR_BASE_URL = "https://mainnet.mirrornode.hedera.com") => ({ cfg: { MODE, HCS_TOPIC_ID: "0.0.99", MIRROR_BASE_URL }, run: { decisions: rows }, data: { rows } });

test("LIVE: a row with consensus links to /mainnet/transaction/<consensus>", () => {
  assert.equal(V.hashscanRecord(ctx("LIVE"), 7), "https://hashscan.io/mainnet/transaction/1765000000.123456789");
});
test("the network word comes from the mirror URL", () => {
  assert.equal(V.hashscanRecord(ctx("LIVE", "https://testnet.mirrornode.hedera.com"), 7), "https://hashscan.io/testnet/transaction/1765000000.123456789");
});
test("a row without consensus, an unknown seq and PAPER get no link", () => {
  assert.equal(V.hashscanRecord(ctx("LIVE"), 8), null);
  assert.equal(V.hashscanRecord(ctx("LIVE"), 99), null);
  assert.equal(V.hashscanRecord(ctx("PAPER"), 7), null);
});
test("no topic + message URL form is left in dashboard/js", () => {
  for (const f of readdirSync(new URL("../js/", import.meta.url)).filter((n) => n.endsWith(".mjs"))) {
    const src = readFileSync(new URL(`../js/${f}`, import.meta.url), "utf8");
    assert.ok(!/\/topic\/[^`'"\n]*\/message\//.test(src), `${f} still builds a topic/message URL`);
  }
});
