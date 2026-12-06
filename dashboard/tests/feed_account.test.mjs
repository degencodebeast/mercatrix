// Ticket 25 follow-up (controller): account-wide state records (HALTED, REDUCING, rearm) are listed in the decision feed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rec = (k, extra = {}) => ({ k, ri: "r1", t: "2026-12-05T14:00:00Z", ...extra });
const rows = [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: rec("quote", { m: "mA", f: 40, u: 2, b: 38, a: 42 }) },
  { seq: 3, rec: rec("state", { cz: "stale_ref", to: "REDUCING", t: "2026-12-05T14:00:05Z" }), consensus: "1765000005.000000001" },
  { seq: 4, rec: rec("state", { cz: "operator", to: "ACTIVE", t: "2026-12-05T14:00:10Z" }) },
  { seq: 5, rec: rec("hold", { m: "mA", code: "x", t: "2026-12-05T14:00:12Z" }) },
];
const ctx = (cfg = { MODE: "PAPER" }) => {
  const run = M.splitRun(rows);
  return { cfg, data: { rows }, run, rows: [], selRec: null, recMissing: false, stale: { stale: false }, baseUrl: "https://x.test/board" };
};
const trs = (el) => { const out = []; walk(el, (n) => { if (n.tag === "tr" && n.attrs?.["data-seq"]) out.push(n); }); return out; };

test("25-fu: the feed lists account state records among the decisions, newest first, labelled account", () => {
  const t = trs(V.renderFeed(ctx()));
  assert.deepEqual(t.map((n) => Number(n.attrs["data-seq"])), [5, 4, 3, 2]);
  const st = t.find((n) => n.attrs["data-seq"] === "3");
  assert.match(textOf(st), /account/);
  assert.match(textOf(st), /REDUCING/);
  assert.match(textOf(st), /stale_ref/);
  assert.equal(st.attrs["data-kind"], "state");
});

test("25-fu: a state row has its HCS HashScan link in LIVE", () => {
  const live = ctx({ MODE: "LIVE", HCS_TOPIC_ID: "0.0.77", MIRROR_BASE_URL: "https://mainnet-public.mirrornode.hedera.com" });
  const st = trs(V.renderFeed(live)).find((n) => n.attrs["data-seq"] === "3");
  let href = null;
  walk(st, (n) => { if (n.tag === "a" && /hashscan/.test(n.attrs.href ?? "")) href = n.attrs.href; });
  assert.equal(href, "https://hashscan.io/mainnet/transaction/1765000005.000000001");
});

test("25-fu: the Account filter keeps only state records; market filters drop them", () => {
  const seqs = (f) => trs(V.renderFeed(ctx(), f)).map((n) => Number(n.attrs["data-seq"]));
  assert.deepEqual(seqs("state"), [4, 3]);
  assert.deepEqual(seqs("hold"), [5]);
});
