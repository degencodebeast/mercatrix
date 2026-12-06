// Batch 6 B2: "All prices up to date" when every source is fresh; otherwise the stale source by name. Nothing is claimed with no source to read.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const L = await import("../js/live.mjs");

const ok = (name) => ({ name, state: "ok", label: "read 3 s ago" });

test("every source ok, the agent's status fresh: 'All prices up to date'", () => {
  assert.deepEqual(L.freshness([ok("Prism book"), ok("Deribit")], { statusStale: false }), { ok: true, text: "All prices up to date" });
});

test("a stale or missing source is named, with its own label", () => {
  const f = L.freshness([ok("Prism book"), { name: "Deribit", state: "stale", label: "stale, last read 41 s ago" }, { name: "Polymarket 40c", state: "none", label: "no read yet" }], { statusStale: false });
  assert.equal(f.ok, false);
  assert.equal(f.text, "Not up to date: Deribit (stale, last read 41 s ago); Polymarket 40c (no read yet)");
});

test("a stale agent status is named too, even when every price source is fresh", () => {
  const f = L.freshness([ok("Prism book")], { statusStale: true });
  assert.equal(f.ok, false);
  assert.equal(f.text, "Not up to date: the agent's status");
});

test("nothing to read (no live layer): no claim at all", () => {
  assert.equal(L.freshness([], { statusStale: false }), null);
  assert.equal(L.freshness([], { statusStale: true }).ok, false, "a stale status is still said");
});

test("a page that lost the server does not claim fresh prices", () => {
  const f = L.freshness([ok("Prism book")], { statusStale: false, lostServer: true });
  assert.equal(f.ok, false);
  assert.match(f.text, /could not reach the server/);
});

test("the board's timeline shows the line under the holding row, in the colours the state asks for", async () => {
  const M = await import("../js/model.mjs");
  const V = await import("../js/views_board.mjs");
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z", cfg: { inv: 1 } } }, { seq: 2, rec: { k: "hold", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", code: "x", f: 40, u: 2 } }];
  const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:30Z", holding_usd: { mA: 0 }, markets: [{ market: "mA", title: "T", fair: 0.4, u: 0.02, foreign: [] }] };
  const run = M.splitRun(rows);
  const ctx = { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], stale: { stale: false }, nowMs: Date.parse("2026-12-05T14:01:00Z") };
  V.setLive({ watch() {}, state: () => ({ data: { book: { source: { name: "Prism book", state: "ok", label: "read 2 s ago" }, bids: [], asks: [] }, refs: [{ name: "Deribit", state: "ok", label: "read 4 s ago" }] } }) });
  const line = (el) => { let t = null; walk(el, (n) => { if (n.attrs?.["data-fresh"]) t = n; }); return t; };
  const a = line(V.renderTimeline(ctx));
  assert.equal(textOf(a), "All prices up to date");
  assert.match(a.className, /fresh-ok/);
  V.setLive({ watch() {}, state: () => ({ data: { book: { source: { name: "Prism book", state: "stale", label: "stale, last read 40 s ago" }, bids: [], asks: [] }, refs: [] } }) });
  const b = line(V.renderTimeline(ctx));
  assert.equal(textOf(b), "Not up to date: Prism book (stale, last read 40 s ago)");
  assert.match(b.className, /fresh-warn/);
  V.setLive(null);
  assert.equal(line(V.renderTimeline({ ...ctx, stale: { stale: false } })), null, "no live layer: no claim");
});
