// Item 6 (a): the axis marks "start" (first record of the run) and "you opened the page" (the page's own open time).
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, min) => ({ seq, t: new Date(T0 + min * 60_000).toISOString(), kind: "hold", code: "x", f: 40, u: 2 });
const pts = [pt(1, 0), pt(2, 4), pt(3, 10)];
const draw = (o) => C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 18 * 60_000, mode: "PAPER", ...o });
const words = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "text" && /tl-markword/.test(n.attrs.class ?? "")) out.push(textOf(n)); }); return out; };

test("axisMarks: only a time inside the axis is marked, with its clock", () => {
  const base = { t0: T0, nowMs: T0 + 18 * 60_000 };
  assert.deepEqual(C.axisMarks({ ...base, openedMs: T0 + 16 * 60_000, startMs: T0 }).map((m) => m.text), ["14:00 start", "14:16 you opened the page"]);
  assert.deepEqual(C.axisMarks({ ...base, openedMs: T0 - 60_000, startMs: T0 - 5 * 60_000 }).map((m) => [m.kind, m.text, m.ms]), [["start", "\u25c2 13:55 start", T0]], "the run started before the axis: its word is pinned to the left end and says the real time; a page opened before the axis is not marked");
  assert.deepEqual(C.axisMarks({ ...base, openedMs: T0 + 19 * 60_000, startMs: NaN }), [], "after now, or no time: not marked");
  assert.deepEqual(C.axisMarks({ ...base, openedMs: null, startMs: undefined }), []);
});

test("the timeline draws the marks under the axis, from the times it is given; none when it has none", () => {
  const svg = draw({ openedMs: T0 + 16 * 60_000, startMs: T0 });
  assert.deepEqual(words(svg).sort(), ["14:00 start", "14:16 you opened the page"]);
  assert.deepEqual(words(draw({})), []);
  const g = svg.xhGeom, [, , , hgt] = svg.attrs.viewBox.split(" ").map(Number);
  assert.ok(hgt > g.AX + 10, "the drawing is taller by the mark row");
  const wordsNarrow = words(draw({ openedMs: T0 + 16 * 60_000, startMs: T0, narrow: true }));
  assert.equal(wordsNarrow.length, 2);
});

test("marks that would meet stack in lanes, each inside the drawing", () => {
  const svg = draw({ openedMs: T0 + 1 * 60_000, startMs: T0 });
  const [, , w] = svg.attrs.viewBox.split(" ").map(Number);
  const ws = []; walk(svg, (n) => { if (n.tag === "text" && /tl-markword/.test(n.attrs.class ?? "")) ws.push({ x: Number(n.attrs.x), y: Number(n.attrs.y), t: textOf(n) }); });
  assert.equal(ws.length, 2);
  assert.notEqual(ws[0].y, ws[1].y, "two lanes");
  for (const m of ws) assert.ok(m.x >= 0 && m.x + m.t.length * 6 <= w + 1, `${m.t} inside`);
});

test("the board's timeline takes the page's open time and the run's first record time (the config record)", async () => {
  const M = await import("../js/model.mjs");
  const V = await import("../js/views_board.mjs");
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: new Date(T0).toISOString() } },
    ...[0, 4, 10].map((m, i) => ({ seq: i + 2, rec: { k: "hold", m: "mA", ri: "r1", t: new Date(T0 + m * 60_000).toISOString(), code: "x", f: 40, u: 2 } }))];
  const run = M.splitRun(rows);
  const status = { trading_state: "ACTIVE", at: new Date(T0).toISOString(), markets: [{ market: "mA", title: "T", fair: 0.4, u: 0.02, foreign: [] }] };
  const ctx = { cfg: { MODE: "PAPER" }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], nowMs: T0 + 18 * 60_000, openedMs: T0 + 16 * 60_000 };
  const all = []; walk(V.renderTimeline(ctx), (n) => { if (n.tag === "text" && /tl-markword/.test(n.attrs.class ?? "")) all.push(textOf(n)); });
  assert.ok(all.includes("14:00 start") && all.includes("14:16 you opened the page"), all.join("|"));
});

test("B3: a run that started before the first record on this axis still shows its start, pinned to the left end, in the row under the axis", () => {
  const svg = C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 18 * 60_000, mode: "PAPER", startMs: T0 - 30 * 60_000, openedMs: T0 + 16 * 60_000 });
  assert.deepEqual(words(svg).sort(), ["13:30 ◂ start".replace("13:30 ◂ start", "◂ 13:30 start"), "14:16 you opened the page"].sort());
  const lines = []; walk(svg, (n) => { if (n.tag === "line" && n.attrs.class === "tl-mark") lines.push(Number(n.attrs.x1)); });
  assert.ok(Math.min(...lines) <= svg.xhGeom.plotL + 0.1, "the start line is at the left end of the plot");
});

test("B3: a start within 2 minutes of the left end is simply there, without the arrow", () => {
  assert.deepEqual(C.axisMarks({ t0: T0, nowMs: T0 + 18 * 60_000, openedMs: NaN, startMs: T0 - 60_000 }).map((m) => m.text), ["13:59 start"]);
});
