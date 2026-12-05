// 12f (c): rule diff boxes are headed with a plain venue and market name, never the raw ref key.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, walk } from "./helpers.mjs";

installFakeDom();
const { renderRules } = await import("../js/views_panels.mjs");

const text = (n) => (n.text !== undefined ? n.text : (n.children ?? []).map(text).join(""));
const RAW = "Polymarket|will-bitcoin-dip-to-60k-in-december-2026|";
const rules = [{ ref: RAW, venue_text: "v", ref_text: "r", clause: null, clause_kind: null, match: "SAME" },
  { ref: "Deribit|BTC-18DEC26-60000-C@2026-12-16T18", venue_text: "v", ref_text: null, clause: null, clause_kind: null, match: "SAME" }];
const ctx = { cfg: { API_BASE_URL: "" }, rows: [{ market: "mkt-1", title: "Will HBAR be at or above $0.30 on December 16, 2026?" }] };

test("rule diff headings show venue and market name, not the raw ref key", async () => {
  const root = await renderRules(ctx, "mkt-1", async () => ({ ok: true, status: 200, json: async () => rules }));
  const heads = [];
  walk(root, (n) => { if (n.tag === "h3") heads.push(text(n)); });
  assert.equal(heads.length, 2);
  assert.equal(heads[0], "Polymarket: Will bitcoin dip to 60k in december 2026");
  assert.equal(heads[1], "Deribit: BTC-18DEC26-60000-C");
  assert.ok(!text(root).includes("|"), "the raw ref key is not shown");
  assert.ok(!text(root).includes("@2026"), "no instrument time suffix");
});
