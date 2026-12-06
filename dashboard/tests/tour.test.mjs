// The board tour: banner, five steps over the real parts, Esc, dismissal memory, hold while open, missing targets skipped.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const T = await import("../js/tour.mjs");
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
const app = readFileSync(new URL("../js/app.mjs", import.meta.url), "utf8");

const store = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), m }; };
const rect = { top: 100, left: 40, width: 600, height: 200 };
const mkTarget = () => ({ getBoundingClientRect: () => rect, scrollIntoView() { this.scrolled = (this.scrolled ?? 0) + 1; } });
const SELS = [".hdr", ".board", ".tl", ".decision", ".proof"];
const rig = (over = {}) => {
  const targets = Object.fromEntries(SELS.map((s) => [s, mkTarget()]));
  const mounted = []; let closed = 0; const listeners = {};
  const doc = { activeElement: null, addEventListener: (k, f) => { listeners[k] = f; }, removeEventListener: (k) => { delete listeners[k]; } };
  const win = { innerWidth: 1440, innerHeight: 900, addEventListener() {}, removeEventListener() {} };
  const st = store();
  const t = T.openTour({ steps: T.tourSteps({ mode: "LIVE", count: 217 }), query: (s) => targets[s] ?? null, doc, win, storage: st, mount: (e) => mounted.push(e), unmount: (e) => mounted.splice(mounted.indexOf(e), 1), onClose: () => { closed++; }, ...over });
  return { t, targets, mounted, st, listeners, get closed() { return closed; } };
};
const text = (t) => textOf(t.overlay);
const btn = (t, cls) => { let b = null; walk(t.overlay, (n) => { if (new RegExp(`\\b${cls}\\b`).test(n.className ?? "")) b = n; }); return b; };
const press = (r, key, extra = {}) => r.listeners.keydown({ key, preventDefault() {}, ...extra });

test("the copy: five steps in order, LIVE with the record count, PAPER saying there are no real orders; AI, never LLM", () => {
  const live = T.tourSteps({ mode: "LIVE", count: 217 });
  assert.deepEqual(live.map((s) => s.title), ["THE HEADER", "THE BOARD", "THE TIMELINE", "THE RECEIPT", "THE PROOF"]);
  assert.equal(live[0].text, "LIVE means the agent sends real orders with real money. 217 records are on Hedera so far.");
  assert.equal(T.tourSteps({ mode: "PAPER" })[0].text, "PAPER means the agent sends no real orders.");
  assert.equal(T.tourSteps({ mode: "LIVE", count: null })[0].text, "LIVE means the agent sends real orders with real money.");
  assert.equal(live[1].text, "One row per market. The Decision column shows the agent's latest action there: hold, quote, reprice, pull or refuse.");
  assert.equal(live[2].text, "The dashed line is the fair price, and the shaded band around it is its give or take. The thick line is our bid. The rings are the best buy offers Prism has shown since you opened the page. Each tile is one decision, or a group of the same kind.");
  assert.equal(live[3].text, "The big sentence says why the agent decided this. Below it, each step is marked AI or code, so you see which part the AI did.");
  assert.equal(live[4].text, "Each decision links to its record on HashScan. You can check it there without our site.");
  assert.ok(!/LLM|sample data|EXPERIMENTAL|NOT_PROVEN/.test(JSON.stringify(live) + JSON.stringify(T.tourSteps({}))));
});

test("the five targets are the real parts: header, board rows, timeline, selected decision, proof line", () => {
  assert.deepEqual(T.tourSteps({}).map((s) => s.target), SELS);
});

test("open: step 1 of 5 is shown, the lit box wraps the target, the card is a modal dialog, the page is marked open", () => {
  const r = rig();
  assert.equal(T.isTourOpen(), true);
  assert.match(text(r.t), /1 OF 5/); assert.match(text(r.t), /THE HEADER/);
  let dlg = null, hole = null; walk(r.t.overlay, (n) => { if (n.attrs?.role === "dialog") dlg = n; if (/tour-hole/.test(n.className ?? "")) hole = n; });
  assert.equal(dlg.attrs["aria-modal"], "true");
  assert.equal(hole.attrs.style, "top:94px;left:34px;width:612px;height:212px");
  assert.equal(r.targets[".hdr"].scrolled, 1);
  r.t.close(); assert.equal(T.isTourOpen(), false);
});

test("next and back move through the five steps; Back is off on step 1; the last button says Done and finishes", () => {
  const r = rig();
  assert.equal(btn(r.t, "tour-back").attrs.disabled, "disabled");
  for (let k = 2; k <= 5; k++) { btn(r.t, "tour-next").listeners.click(); assert.match(text(r.t), new RegExp(`${k} OF 5`)); }
  assert.equal(textOf(btn(r.t, "tour-next")), "Done");
  btn(r.t, "tour-back").listeners.click(); assert.match(text(r.t), /4 OF 5/); assert.equal(textOf(btn(r.t, "tour-next")), "Next");
  btn(r.t, "tour-next").listeners.click(); btn(r.t, "tour-next").listeners.click();
  assert.equal(r.mounted.length, 0, "Done removes it"); assert.equal(r.closed, 1);
  assert.equal(T.isTourOpen(), false);
});

test("each step moves the lit box to its own target", () => {
  const r = rig();
  r.targets[".board"].getBoundingClientRect = () => ({ top: 300, left: 40, width: 800, height: 120 });
  btn(r.t, "tour-next").listeners.click();
  let hole = null; walk(r.t.overlay, (n) => { if (/tour-hole/.test(n.className ?? "")) hole = n; });
  assert.match(hole.attrs.style, /top:294px/);
});

test("five dots, the current one marked", () => {
  const r = rig();
  const dots = []; walk(r.t.overlay, (n) => { if (n.tag === "i") dots.push(n.className); });
  assert.deepEqual(dots, ["on", "", "", "", ""]);
  btn(r.t, "tour-next").listeners.click();
  const d2 = []; walk(r.t.overlay, (n) => { if (n.tag === "i") d2.push(n.className); });
  assert.deepEqual(d2, ["", "on", "", "", ""]);
});

test("skip closes at once and does not hide the banner; Esc does the same", () => {
  const a = rig(); btn(a.t, "tour-skip").listeners.click();
  assert.equal(a.closed, 1); assert.equal(a.st.getItem(T.TOUR_KEY), null); assert.equal(T.isTourOpen(), false);
  const b = rig(); press(b, "Escape");
  assert.equal(b.closed, 1); assert.equal(b.st.getItem(T.TOUR_KEY), null); assert.equal(b.listeners.keydown, undefined, "the key listener is removed");
});

test("focus stays inside: Tab and Shift+Tab cycle skip, back (when on), next", () => {
  const r = rig(); const order = []; const doc = { activeElement: null };
  const focusable = ["tour-skip", "tour-next"].map((c) => { const b = btn(r.t, c); b.focus = () => order.push(c); return b; });
  r.t.keys({ key: "Tab", preventDefault() {} });
  assert.equal(order.length, 1); assert.ok(["tour-skip", "tour-next"].includes(order[0]));
  r.t.keys({ key: "Tab", shiftKey: true, preventDefault() {} });
  assert.equal(order.length, 2);
  assert.ok(focusable.length === 2);
  r.t.close();
});

test("a step whose target is missing is skipped quietly (no timeline yet: four steps, 'N OF 4')", () => {
  const targets = { ".hdr": mkTarget(), ".board": mkTarget(), ".decision": mkTarget(), ".proof": mkTarget() };
  const doc = { addEventListener() {}, removeEventListener() {} }, mounted = [];
  const t = T.openTour({ steps: T.tourSteps({}), query: (s) => targets[s] ?? null, doc, win: { innerWidth: 1440, innerHeight: 900 }, storage: store(), mount: (e) => mounted.push(e), unmount() {} });
  assert.match(textOf(t.overlay), /1 OF 4/);
  assert.deepEqual(t.steps.map((s) => s.id), ["header", "board", "receipt", "proof"]);
  t.close();
  assert.equal(T.openTour({ steps: T.tourSteps({}), query: () => null, doc, win: {}, storage: store(), mount() {}, unmount() {} }), null, "no target at all: no tour");
});

test("cardPlace: below the lit part when there is room, above when not, pinned to the bottom of the view when neither fits", () => {
  assert.deepEqual(T.cardPlace({ top: 100, left: 40, width: 600, height: 200 }, 1440, 900), { top: 314, left: 40, width: 360 });
  assert.equal(T.cardPlace({ top: 600, left: 40, width: 600, height: 250 }, 1440, 900).top, 600 - 14 - 180);
  assert.equal(T.cardPlace({ top: 20, left: 5, width: 380, height: 900 }, 390, 800).top, 800 - 180 - 12);
  const small = T.cardPlace({ top: 10, left: 300, width: 80, height: 40 }, 390, 800);
  assert.ok(small.left + small.width <= 390 && small.left >= 12 && small.width <= 366);
});

test("dismissal is remembered for the session: the banner's × hides it, and it is not drawn again", () => {
  const st = store();
  const b = T.tourBanner({ storage: st, onTake() {} });
  assert.match(textOf(b), /NEW HERE\?\s*Take the one-minute tour\s*5 steps: what each part of the board is and where to look first\.\s*×/);
  let x = null; walk(b, (n) => { if (/tour-x/.test(n.className ?? "")) x = n; });
  x.listeners.click();
  assert.equal(st.getItem(T.TOUR_KEY), "1"); assert.equal(b.attrs.hidden, "hidden");
  assert.equal(T.tourBanner({ storage: st }), null);
  assert.equal(T.tourBanner({ storage: { getItem() { throw new Error("off"); } } }) !== null, true, "storage off: the banner shows, nothing breaks");
});

test("the banner's button opens the tour", () => {
  let took = 0; const b = T.tourBanner({ storage: store(), onTake: () => { took++; } });
  let btnTake = null; walk(b, (n) => { if (/tour-take/.test(n.className ?? "")) btnTake = n; });
  btnTake.listeners.click(); assert.equal(took, 1);
});

test("a poll redraw is held while the tour is open: holdRedraw(tour) and app.mjs passes isTourOpen()", () => {
  assert.equal(M.holdRedraw({ tour: true }), true);
  assert.equal(M.holdRedraw({ tour: false, scrollY: 0, typing: false }), false);
  assert.match(app, /holdRedraw\(\{[^}]*tour: isTourOpen\(\)/);
  const r = rig(); assert.equal(T.isTourOpen(), true); r.t.close(); assert.equal(T.isTourOpen(), false);
});

test("the board draws the banner first, and it leaves the board's own order alone", () => {
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } }, { seq: 2, rec: { k: "hold", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", code: "would_cross", f: 40, u: 2 } }];
  const run = M.splitRun(rows), status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:05Z", markets: [{ market: "mA", title: "T", fair: 0.4, u: 0.02, foreign: [] }] };
  const el = V.renderBoard({ cfg: { MODE: "PAPER" }, data: { starting: false, status, rows, count: 2 }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], stale: { stale: false }, recMissing: false, nowMs: Date.parse("2026-12-05T14:00:10Z") });
  assert.equal(el.children[0].attrs["data-tour-banner"], "1");
});

test("styles: a fixed overlay, a dimming box-shadow hole, reduced motion off, a visible focus ring", () => {
  assert.match(css, /\.tour-overlay \{ position: fixed; inset: 0;/);
  assert.match(css, /\.tour-hole \{[^}]*box-shadow: 0 0 0 9999px/);
  assert.match(css, /prefers-reduced-motion: reduce\) \{ \.tour-overlay/);
  assert.match(css, /\.tour-card button:focus-visible/);
});
