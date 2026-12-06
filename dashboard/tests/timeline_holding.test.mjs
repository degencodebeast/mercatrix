// Item 6 (c): "holding: USD x · most it may hold: USD y" under the timeline: x from /status holding_usd[market], y from the config record (inv).
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rows = (cfg) => [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z", cfg } },
  { seq: 2, rec: { k: "hold", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", code: "x", f: 40, u: 2 } }];
const ctxFor = (status, cfg = { inv: 1 }) => { const rs = rows(cfg), run = M.splitRun(rs); return { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows: rs }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], nowMs: Date.parse("2026-12-05T14:01:00Z") }; };
const st = (holding) => ({ trading_state: "ACTIVE", at: "2026-12-05T14:00:30Z", markets: [{ market: "mA", title: "T", fair: 0.4, u: 0.02, foreign: [] }], ...(holding === undefined ? {} : { holding_usd: holding }) });
const line = (el) => { let t = null; walk(el, (n) => { if (n.attrs?.["data-holding"]) t = textOf(n); }); return t; };

test("the holding line reads x from /status holding_usd for this market and y from the config record, rounded", () => {
  assert.equal(line(V.renderTimeline(ctxFor(st({ mA: 0 })))), "holding: USD 0.00 · most it may hold: USD 1.00");
  assert.equal(line(V.renderTimeline(ctxFor(st({ mA: 0.1 + 0.2, mB: 9 }), { inv: 2.5 }))), "holding: USD 0.30 · most it may hold: USD 2.50");
  assert.equal(M.holdingLine(st({ mA: 1 / 3 }), { inv: 1 }, "mA"), "holding: USD 0.33 · most it may hold: USD 1.00");
});

test("omitted when /status has no holding for the market (or a bad value); the limit is left out when the config lacks it", () => {
  assert.equal(line(V.renderTimeline(ctxFor(st(undefined)))), null, "no holding_usd at all");
  assert.equal(line(V.renderTimeline(ctxFor(st({ mB: 3 })))), null, "none for this market");
  assert.equal(line(V.renderTimeline(ctxFor(st({ mA: -1 })))), null, "negative");
  assert.equal(line(V.renderTimeline(ctxFor(st({ mA: "x" })))), null);
  assert.equal(line(V.renderTimeline(ctxFor(null))), null, "no status");
  assert.equal(line(V.renderTimeline(ctxFor(st({ mA: 0.5 }), {}))), "holding: USD 0.50", "no limit in the config: only the holding");
});

// ---- B1: the design's holding row: "holding: USD 0.00", a line from nothing to the limit with the held part filled, "max USD 1.00" ----
const parts = (el) => { let row = null; walk(el, (n) => { if (n.attrs?.["data-holding"]) row = n; }); return row; };
const kids = (n, cls) => { const out = []; walk(n, (m) => { if (new RegExp(`\\b${cls}\\b`).test(m.className ?? "")) out.push(m); }); return out; };

test("B1: the holding row is the holding word, a line to the limit with the held part filled, and the limit word", () => {
  const row = parts(V.renderTimeline(ctxFor(st({ mA: 0.25 }), { inv: 1 })));
  assert.match(row.className, /tl-hold/);
  assert.equal(textOf(kids(row, "tl-hold-now")[0]), "holding: USD 0.25");
  assert.equal(textOf(kids(row, "tl-hold-max")[0]), "most it may hold: USD 1.00");
  const fill = kids(row, "tl-hold-fill")[0];
  assert.equal(fill.attrs?.style ?? fill.style?.width, "width:25%");
});

test("B1: the filled part is the share of the limit, never over the whole line; with no limit there is no line, only the holding word", () => {
  assert.equal(kids(parts(V.renderTimeline(ctxFor(st({ mA: 3 }), { inv: 1 }))), "tl-hold-fill")[0].attrs.style, "width:100%");
  const noLimit = parts(V.renderTimeline(ctxFor(st({ mA: 0.5 }), {})));
  assert.equal(kids(noLimit, "tl-hold-track").length, 0);
  assert.equal(kids(noLimit, "tl-hold-max").length, 0);
  assert.equal(textOf(noLimit), "holding: USD 0.50");
});
