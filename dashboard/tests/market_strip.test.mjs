// The market header strip (design): the market's title, the market tabs, and when Prism closes the market. Tabs are the markets on the board; a click does what a click on a board row does.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const T = { A: "Will HBAR be at or above $0.05 on December 16, 2026 at 18:00 UTC?", B: "Will BTC be at or above $60,000 on December 16, 2026 at 18:00:00 UTC?", C: "Will the Fed cut rates in December?" };
const mkRows = (ids) => [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  ...ids.map((id, i) => ({ seq: 10 + i, rec: { k: "hold", m: id, ri: "r1", t: `2026-12-05T14:0${i}:00Z`, code: "would_cross", f: 40, u: 2 } }))];
const ctxOf = (ids, sel = ids[0], titles = { mA: T.A, mB: T.B, mC: T.C }) => {
  const rows = mkRows(ids), run = M.splitRun(rows);
  const status = { trading_state: "ACTIVE", at: "2026-12-05T14:09:00Z", markets: ids.map((m) => ({ market: m, title: titles[m], fair: 0.4, u: 0.02, foreign: [] })) };
  return { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions.find((d) => d.rec.m === sel), stale: { stale: false }, recMissing: false, nowMs: Date.parse("2026-12-05T14:10:00Z") };
};
const strip = (ctx) => { let s = null; walk(V.renderBoard(ctx), (n) => { if (n.attrs?.["data-strip"]) s = n; }); return s; };
const all = (el, pred) => { const out = []; walk(el, (n) => { if (pred(n)) out.push(n); }); return out; };
const tabs = (s) => all(s, (n) => n.attrs?.role === "tab");

test("the strip shows the selected market's own short title, big, on the left", () => {
  const s = strip(ctxOf(["mA", "mB"], "mA"));
  assert.equal(textOf(all(s, (n) => /\bms-title\b/.test(n.className ?? ""))[0]), "HBAR at or above USD 0.05 on December 16");
  assert.equal(all(s, (n) => n.tag === "h2").length, 1);
});

test("tabs list the markets on the board, the selected one aria-selected; each tab is a focusable button", () => {
  const s = strip(ctxOf(["mA", "mB", "mC"], "mB"));
  assert.deepEqual(tabs(s).map(textOf), ["HBAR", "BTC", "FED"]);
  assert.deepEqual(tabs(s).map((t) => t.attrs["aria-selected"]), ["false", "true", "false"]);
  for (const t of tabs(s)) { assert.equal(t.tag, "button"); assert.notEqual(t.attrs.tabindex, "-1"); }
  assert.equal(s.attrs["data-strip"], "1");
  assert.equal(all(s, (n) => n.attrs?.role === "tablist").length, 1);
});

test("a click on a tab does what a click on the board row does: open that market's newest record in the URL hash", () => {
  globalThis.location = { hash: "" };
  const ctx = ctxOf(["mA", "mB"], "mA");
  tabs(strip(ctx))[1].listeners.click();
  assert.equal(globalThis.location.hash, "receipt=11", "market mB's newest record");
  const rowsEl = []; walk(V.renderBoard(ctx), (n) => { if (/board-row/.test(n.className ?? "")) rowsEl.push(n); });
  globalThis.location.hash = "";
  rowsEl[1].listeners.click();
  assert.equal(globalThis.location.hash, "receipt=11", "the same hash a row click writes");
});

test("one market: no tab bar, the title and the close time stay", () => {
  const s = strip(ctxOf(["mA"], "mA"));
  assert.equal(tabs(s).length, 0);
  assert.equal(all(s, (n) => n.attrs?.role === "tablist").length, 0);
  assert.match(textOf(s), /HBAR at or above USD 0\.05/);
});

test("Prism closes <date, time UTC> from the title's own resolution date, date in bold; omitted (and nothing said) when the title has none", () => {
  const s = strip(ctxOf(["mA", "mC"], "mA"));
  const close = all(s, (n) => /\bms-close\b/.test(n.className ?? ""))[0];
  assert.equal(textOf(close), "Prism closes Dec 16, 18:00 UTC");
  assert.equal(textOf(all(close, (n) => n.tag === "b")[0]), "Dec 16, 18:00 UTC");
  assert.match(textOf(strip(ctxOf(["mB", "mA"], "mB"))), /Prism closes Dec 16, 18:00 UTC/, "seconds in the title are dropped");
  const none = strip(ctxOf(["mC", "mA"], "mC"));
  assert.equal(all(none, (n) => /\bms-close\b/.test(n.className ?? "")).length, 0);
  assert.ok(!/closes/.test(textOf(none)));
});

test("M.closeOf: only a full 'Month D, YYYY at HH:MM UTC' counts; the text 'sample data' is never printed", () => {
  assert.equal(M.closeOf("Will X happen on January 3, 2027 at 09:05 UTC?"), "Jan 3, 09:05 UTC");
  assert.equal(M.closeOf("Will X happen by December 16?"), null);
  assert.equal(M.closeOf(null), null);
  assert.ok(!/sample data/.test(textOf(strip(ctxOf(["mA", "mB"])))));
});

test("the strip sits above the selected-decision block, after the board rows", () => {
  const el = V.renderBoard(ctxOf(["mA", "mB"]));
  const order = []; walk(el, (n) => { if (n.attrs?.["data-strip"]) order.push("strip"); if (n.attrs?.["aria-label"] === "Selected decision") order.push("decision"); if (/\bboard\b/.test(n.className ?? "") && n.attrs?.["aria-label"] === "Markets") order.push("rows"); });
  assert.deepEqual(order, ["rows", "strip", "decision"]);
});

test("styles: the selected tab is bold with a thick underline; the strip wraps (no page scroll at 390)", () => {
  assert.match(css, /\.ms-tab\[aria-selected="true"\] \{[^}]*font-weight: 700[^}]*border-bottom: 3px solid var\(--ink\)/);
  assert.match(css, /\.mstrip \{[^}]*flex-wrap: wrap/);
});
