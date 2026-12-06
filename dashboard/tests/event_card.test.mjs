// Ticket 25 item 7: an event card when a past record is picked from a marker or a feed row: one sentence from the record
// fields, Back to live, Copy link (?rec=). Real record data only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rec = (k, m, extra = {}, t = "2026-12-05T14:00:00Z") => ({ k, m, ri: "r1", t, ...extra });
const prev = rec("quote", "mA", { f: 30, u: 2, b: 25, a: 31 });
const repriceCancel = rec("reprice", "mA", { rph: "cancel", why: "cancelled bid 25c", tx: "0.0.1@9.9", f: 33 });
const repricePlace = rec("reprice", "mA", { f: 33, u: 2, b: 28, a: 31 });

test("25-7: the event sentence: kind, market, price moves from the previous record, what happened at the venue", () => {
  const e = M.eventLine(repricePlace, "HBAR", prev);
  assert.equal(e.text, "REPRICE · HBAR · bid 25c → 28c · fair 30c → 33c · new bid and ask signed off-chain");
  const c = M.eventLine(repriceCancel, "HBAR", prev);
  assert.equal(c.text, "REPRICE · HBAR · fair 30c → 33c · cancel on-chain");
  assert.equal(c.tx, "0.0.1@9.9");
});

test("25-7: no previous record: the numbers of this record only; a hold names its code; a refuse its class", () => {
  assert.equal(M.eventLine(rec("quote", "mA", { f: 30, u: 2, b: 25, a: 31 }), "HBAR", null).text, "QUOTE · HBAR · bid 25c · ask 31c · fair 30c · new bid and ask signed off-chain");
  assert.equal(M.eventLine(rec("hold", "mA", { code: "would_cross" }), "HBAR", null).text, "HOLD · HBAR · would_cross");
  assert.equal(M.eventLine(rec("refuse", "mB", { mc: "DIFFERENT", code: "different" }), "BTC", null).text, "REFUSE · BTC · DIFFERENT");
  assert.equal(M.eventLine(rec("pull", "mB", { tx: "0.0.1@1.1" }), "BTC", null).text, "PULL · BTC · cancel on-chain");
});

const ctxFor = (want, rs, mode = "PAPER") => {
  const run = M.splitRun(rs);
  const { selRec } = M.pickRecord(run.decisions, want);
  return { cfg: { MODE: mode, MIRROR_BASE_URL: "https://mainnet-public.mirrornode.hedera.com" }, data: { rows: rs, starting: false, status: null }, run, rows: M.boardRows(null, run.decisions), selRec,
    recMissing: false, stale: { stale: false }, baseUrl: "https://x.test/board" };
};
const rs = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } }, { seq: 2, rec: prev }, { seq: 3, rec: repriceCancel }, { seq: 4, rec: rec("hold", "mA", { code: "would_cross" }) }];
const card = (el) => { let c = null; walk(el, (n) => { if (n.attrs?.["aria-label"] === "Event card") c = n; }); return c; };

test("25-7: picking a past record shows the card: the sentence with its HashScan link, Back to live, Copy link", () => {
  const c = card(V.renderBoard(ctxFor(3, rs)));
  assert.ok(c, "event card");
  assert.match(textOf(c), /REPRICE · mA|REPRICE · /);
  assert.match(textOf(c), /cancel on-chain/);
  const links = []; walk(c, (n) => { if (n.tag === "a") links.push(n.attrs.href); });
  assert.ok(links.some((h) => /hashscan\.io\/mainnet\/transaction\/0\.0\.1%409\.9$/.test(h)), links.join(","));
  assert.ok(links.includes("https://x.test/board#board"), "Back to live");
  assert.match(textOf(c), /Back to live/);
  assert.match(textOf(c), /Copy link/);
});

test("25-7: the newest record is live: no card", () => {
  assert.equal(card(V.renderBoard(ctxFor(null, rs))), null);
  assert.equal(card(V.renderBoard(ctxFor(4, rs))), null);
});

test("25-7: the card holds no colour or size in JS: only CSS classes", () => {
  const c = card(V.renderBoard(ctxFor(3, rs)));
  let styled = false; walk(c, (n) => { if (n.attrs?.style) styled = true; });
  assert.equal(styled, false);
});

const copyButtons = (root) => { let n = 0; walk(root, (x) => { if (x.tag === "button" && String(x.className).split(" ").includes("copy-link")) n += 1; }); return n; };

test("25-7: an event card is shown: exactly one Copy link on the page (the card's), not two", () => {
  const root = V.renderBoard(ctxFor(3, rs));
  assert.ok(card(root));
  assert.equal(copyButtons(root), 1);
  assert.equal(copyButtons(card(root)), 1);
});

test("25-7: no event card (the newest record): the receipt head keeps its Copy link", () => {
  const root = V.renderBoard(ctxFor(4, rs));
  assert.equal(card(root), null);
  assert.equal(copyButtons(root), 1);
});
