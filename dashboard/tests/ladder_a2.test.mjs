// Batch 5 A2: the ladder labels are the design's plain sentences, black text on a box, stacked in lanes above the axis with stems.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const NOW = Date.parse("2026-12-05T14:05:00Z");
const decisions = [
  { seq: 3, rec: { k: "hold", m: "mA", t: "2026-12-05T14:02:00Z", rph: "cancel", why: "cancelled bid 25c; rules differ" } },
  { seq: 4, rec: { k: "quote", m: "mA", t: "2026-12-05T14:04:00Z", f: 33, u: 5, b: 28, a: 38, code: "one_sided_would_cross", why: "fair moved; ask held: would_cross" } },
];
const status = { trading_state: "ACTIVE", markets: [{ market: "mA", title: "T", best_bid: 640000, best_ask: null, fair: 0.33, u: 0.05, our_bid: 280000, our_ask: null,
  foreign: [[640000, 2.1, true], [550000, 3, false]] }] };
const row = () => M.boardRows(status, decisions)[0];
const view = (r, o = {}) => C.ladderView(r, { nowMs: NOW, auto: true, wide: true, ...o });
const all = (el, pred) => { const out = []; walk(el, (n) => { if (pred(n)) out.push(n); }); return out; };
const texts = (el) => all(el, (n) => n.tag === "text" && /ld-l/.test(n.attrs.class ?? "")).map((n) => textOf(n));
const wideSvg = () => C.ladderSvg(row(), { auto: true, wide: true, nowMs: NOW });

test("A2: the labels are the design's sentences", () => {
  const t = texts(wideSvg());
  for (const want of ["our bid 28c", "bid 25c cancelled 3 min ago", "fair price 33c, give or take 5c", `ask held: ${M.plainReason({ code: "would_cross" })}`, "Seed bid 64c"]) assert.ok(t.includes(want), `${want} in ${JSON.stringify(t)}`);
});

test("A2: the blue FAIR chip is gone from the ladder", () => {
  assert.equal(all(wideSvg(), (n) => n.attrs?.class === "ld-chip").length, 0);
  assert.ok(!texts(wideSvg()).some((x) => /^FAIR /.test(x)));
});

test("A2: every label sits on a box and has a stem to its mark", () => {
  const svg = wideSvg();
  const labels = all(svg, (n) => n.tag === "text" && /ld-l/.test(n.attrs.class ?? ""));
  const boxes = all(svg, (n) => n.attrs?.class === "ld-box");
  const stems = all(svg, (n) => n.attrs?.class === "ld-lead");
  assert.equal(boxes.length, labels.length);
  assert.equal(stems.length, labels.length);
  for (const b of boxes) assert.ok(Number(b.attrs.height) > 0 && Number(b.attrs.width) > 0);
});

test("A2: the cancelled label is struck through; the others are not", () => {
  const svg = wideSvg();
  const c = all(svg, (n) => n.tag === "text" && /\bcancelled\b/.test(n.attrs.class ?? ""));
  assert.equal(c.length, 1);
  assert.match(css, /svg \.ld-l\.cancelled[^}]*text-decoration:\s*line-through/);
});

test("A2: other traders stay unlabelled dots (the best offer is in the header); the Seed is a ring on the axis", () => {
  const svg = wideSvg();
  const t = texts(svg);
  assert.ok(!t.some((x) => /best (bid|ask)|other traders/.test(x)));
  const axis = all(svg, (n) => n.attrs?.class === "ld-axis")[0];
  const seed = all(svg, (n) => n.tag === "circle" && /seed/.test(n.attrs.class ?? ""))[0];
  assert.equal(Number(seed.attrs.cy), Number(axis.attrs.y1), "the Seed ring is centred on the axis");
  const other = all(svg, (n) => n.tag === "circle" && /ld-ring/.test(n.attrs.class ?? "") && !/seed/.test(n.attrs.class ?? ""));
  for (const o of other) assert.ok(Number(o.attrs.cy) + Number(o.attrs.r) < Number(axis.attrs.y1) - Number(seed.attrs.r), "other traders' dots sit above the Seed ring");
  assert.match(css, /svg \.ld-ring\.seed \{[^}]*fill: var\(--paper\)[^}]*stroke: var\(--book\)/);
});

test("A2: our order is a bar, the held order a dashed box, both across the axis", () => {
  const svg = wideSvg();
  const axisY = Number(all(svg, (n) => n.attrs?.class === "ld-axis")[0].attrs.y1);
  for (const cls of ["ld-ours", "ld-held"]) {
    const r = all(svg, (n) => n.attrs?.class === cls)[0];
    assert.ok(r, cls);
    assert.ok(Number(r.attrs.y) < axisY && Number(r.attrs.y) + Number(r.attrs.height) > axisY, `${cls} crosses the axis`);
  }
  assert.match(css, /svg \.ld-held \{[^}]*stroke-dasharray/);
});

test("A2: the band and the fair line run from the top of the drawing to the axis, behind the labels", () => {
  const svg = wideSvg();
  const kids = svg.children;
  const idx = (pred) => kids.findIndex(pred);
  const band = idx((n) => n.attrs?.class === "ld-band"), fair = idx((n) => n.attrs?.class === "ld-fair"), box = idx((n) => n.attrs?.class === "ld-box");
  assert.ok(band >= 0 && fair >= 0 && box > band && box > fair);
  assert.equal(Number(kids[fair].attrs.y1), 6);
});

test("A2: the legend says the number: 'give or take 5c'", () => {
  const t = textOf(view(row()));
  assert.ok(t.includes("give or take 5c"));
  assert.ok(!textOf(view({ ...row(), u: 0 })).includes("give or take 0c"));
});

test("A2: the held reason is in the label on the wide drawing; the narrow note keeps it", () => {
  const el = view(row());
  const notes = all(el, (n) => /ld-note/.test(n.className ?? ""));
  assert.ok(notes.some((n) => textOf(n).includes(M.plainReason({ code: "would_cross" }))));
  assert.ok(notes.filter((n) => /held:/.test(textOf(n))).every((n) => /ld-narrow/.test(n.className)), "the held note shows only where the label is short");
  const narrow = texts(C.ladderSvg(row(), { auto: true, nowMs: NOW }));
  assert.ok(narrow.includes("ask held"), "the narrow label is short: the reason is in the note under it");
});

test("A2: layoutStems: boxes inside the width and never overlapping in a lane; on a sparse row no stem crosses a box", () => {
  const sets = { crowded: [5, 20, 22, 24, 40, 41, 300, 302, 600, 1090, 478, 479], sparse: [60, 300, 520, 700, 900] };
  for (const width of [1100, 480]) for (const [name, all] of Object.entries(sets)) {
    const xs = all.filter((x) => x <= width);
    const items = xs.map((x, i) => ({ id: i, x, text: name === "sparse" ? "our bid 28c" : i % 3 ? "fair price 33c, give or take 5c" : "our bid 28c" }));
    const { placed } = C.layoutStems(items, { width });
    assert.equal(placed.length, items.length);
    for (const p of placed) {
      assert.ok(p.boxLeft >= 0 && p.boxRight <= width, `${width}: ${p.text} inside`);
      assert.ok(p.x >= p.boxLeft - 1 && p.x <= p.boxRight + 1, "the stem meets its own box");
    }
    for (const a of placed) for (const b of placed) {
      if (a === b) continue;
      if (a.lane === b.lane) assert.ok(a.boxRight <= b.boxLeft || b.boxRight <= a.boxLeft, `${width} ${name}: overlap in lane ${a.lane}`);
      if (name === "sparse" && a.lane > b.lane) assert.ok(a.x < b.boxLeft || a.x > b.boxRight, `${width}: stem of "${a.text}" crosses "${b.text}"`);
    }
  }
});
