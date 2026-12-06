// The real LIVE timeline at 1440: no text may sit on other text. The "you opened the page" mark stays left of the NOW edge (the depth note and the
// NOW label are right of it or above it), its line starts under the time labels, and a tile's time span has its own row (outline, drop line and span never meet).
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T04:00:00Z");
const MIN = 60_000;
const hold = (seq, min) => ({ seq, t: new Date(T0 + min * MIN).toISOString(), kind: "hold", code: "would_cross", f: 40, u: 3 });
const pts = [];
for (let i = 0; i < 90; i++) pts.push(hold(i + 1, i * 2));
pts.push({ seq: 200, t: new Date(T0 + 190 * MIN).toISOString(), kind: "quote", f: 40, u: 3, b: 38, a: 44 });
const NOW = T0 + 200 * MIN;
const depth = { book: { bids: [[10, 5], [20, 5], [30, 5], [40, 5]], asks: [[60, 5], [97, 5]] }, fair: { fair: 0.4, u: 0.03 } };
const draw = (o = {}) => C.timelineSvg(pts, {}, null, null, { nowMs: NOW, mode: "PAPER", openedMs: NOW - 20_000, startMs: T0, depth, ...o });
const all = (svg, pred) => { const out = []; walk(svg, (n) => { if (pred(n)) out.push(n); }); return out; };
const CH = 8.2;

test("the opened-the-page mark stays inside the plot, left of the NOW edge", () => {
  const svg = draw(), g = svg.xhGeom;
  const marks = all(svg, (n) => n.tag === "text" && /tl-markword/.test(n.attrs.class ?? ""));
  assert.equal(marks.length, 2);
  for (const m of marks) assert.ok(Number(m.attrs.x) + textOf(m).length * CH <= g.R + 1, `${textOf(m)} ends at ${Number(m.attrs.x) + textOf(m).length * CH}, right of ${g.R}`);
});

test("a mark's line starts under the time labels, so it never runs through the NOW label or a time", () => {
  const svg = draw(), g = svg.xhGeom;
  for (const l of all(svg, (n) => n.tag === "line" && n.attrs.class === "tl-mark")) assert.ok(Number(l.attrs.y1) >= g.AX - 1, `line starts at ${l.attrs.y1}, time labels sit at ${g.AX - 8}`);
});

test("the depth note sits right of the NOW edge, on rows no mark word reaches", () => {
  const svg = draw(), g = svg.xhGeom;
  for (const t of all(svg, (n) => n.tag === "text" && /depth-cap/.test(n.attrs.class ?? ""))) assert.ok(Number(t.attrs.x) > g.R, "right of the edge");
  const words = all(svg, (n) => n.tag === "text" && /tl-markword/.test(n.attrs.class ?? ""));
  for (const w of words) assert.ok(Number(w.attrs.x) + textOf(w).length * CH <= g.R + 1);
});

test("a tile with a time span: the selection outline, the span and the drop line use separate rows", () => {
  const big = pts.find((p) => p.seq === 5);
  const svg = draw({}), sel = C.timelineSvg(pts, {}, null, big.seq, { nowMs: NOW, mode: "PAPER", depth });
  for (const s of [svg, sel]) {
    const spans = all(s, (n) => n.tag === "text" && n.attrs.class === "tl-span");
    assert.ok(spans.length > 0, "a big Hold tile says its time span");
    for (const sp of spans) {
      const top = Number(sp.attrs.y) - 10;
      for (const o of all(s, (n) => n.tag === "rect" && n.attrs.class === "tile-sel")) {
        const near = Math.abs(Number(o.attrs.x) + Number(o.attrs.width) / 2 - Number(sp.attrs.x)) < 1;
        if (near) assert.ok(Number(o.attrs.y) + Number(o.attrs.height) <= top + 1, `outline bottom ${Number(o.attrs.y) + Number(o.attrs.height)} is below the span top ${top}`);
      }
      for (const l of all(s, (n) => n.tag === "line" && /tile-drop|tile-sel-line/.test(n.attrs.class ?? ""))) {
        if (Math.abs(Number(l.attrs.x1) - Number(sp.attrs.x)) < 0.6) assert.ok(Number(l.attrs.y1) >= Number(sp.attrs.y) + 1, `a drop line starts at ${l.attrs.y1}, inside the span row ending at ${sp.attrs.y}`);
      }
    }
  }
});

// ---- a drop line never runs through another tile's time span or tile (real fixture: thousands of records, grouped HOLD chips) ----
import { readFileSync } from "node:fs";
test("no drop line crosses the time text or the tile of another marker (real run)", async () => {
  const M = await import("../js/model.mjs");
  const rows = JSON.parse(readFileSync(new URL("./fixtures/paper_records_real.json", import.meta.url), "utf8"));
  const run = M.splitRun(rows);
  const markets = [...new Set(run.decisions.map((d) => d.rec.m))];
  let checked = 0;
  for (const m of markets) {
    const p = M.timelinePoints(run.decisions, run.states, m);
    if (p.length < 5) continue;
    const svg = C.timelineSvg(p, {}, null, null, { nowMs: Date.parse(p[p.length - 1].t) + 5000, mode: "PAPER" });
    const spans = all(svg, (n) => n.tag === "text" && n.attrs.class === "tl-span").map((n) => ({ x: Number(n.attrs.x) - textOf(n).length * 2.7, w: textOf(n).length * 5.4, y: Number(n.attrs.y) - 10, h: 12 }));
    for (const l of all(svg, (n) => n.tag === "line" && /tile-drop|tile-sel-line/.test(n.attrs.class ?? ""))) {
      const x = Number(l.attrs.x1), y1 = Number(l.attrs.y1), y2 = Number(l.attrs.y2);
      for (const b of spans) { checked++; assert.ok(!(x >= b.x && x <= b.x + b.w && y1 < b.y + b.h && y2 > b.y), `line x=${x.toFixed(1)} ${y1}-${y2} crosses the span text at ${b.x.toFixed(0)},${b.y}`); }
    }
  }
  assert.ok(checked > 0);
});
