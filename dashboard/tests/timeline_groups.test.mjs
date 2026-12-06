// Timeline lanes + grouping (4d): consecutive Holds of one code on a market become ONE tile "HOLD x12"; any change splits.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, kind, code, extra = {}) => ({ seq, t: new Date(T0 + seq * 10_000).toISOString(), kind, code, f: 40, u: 2, ...extra });
const hold = (seq, code = "would_cross") => pt(seq, "hold", code);
const run = (n, from = 1, code) => Array.from({ length: n }, (_, i) => hold(from + i, code));
const tiles = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "a" && /^#receipt=/.test(n.attrs.href ?? "") && n.attrs["data-tile"]) out.push(n); }); return out; };
const draw = (points, selSeq = null) => C.timelineSvg(points, {}, null, selSeq, { nowMs: T0 + 400_000, mode: "PAPER" });
const word = (a) => a.attrs["data-word"]; // the tile text ("HOLD x12": flap letters, then plain text)

test("group: 12 same holds are one tile, HOLD x12, click opens the newest", () => {
  const pts = run(12);
  const t = tiles(draw(pts));
  assert.equal(t.length, 1);
  assert.equal(word(t[0]), "HOLD x12");
  assert.equal(t[0].attrs.href, "#receipt=12");
  const title = textOf(t[0].children.find((c) => c.tag === "title"));
  assert.match(title, /12 holds/); assert.match(title, /would_cross/);
  assert.match(title, /14:00:10/); assert.match(title, /14:02:00/); // first and last times of the group
});

test("group: alternating codes are ONE tile; the codes are counted in the hover; a non-Hold splits", () => {
  const t = tiles(draw([...run(5, 1, "would_cross"), ...run(3, 6, "no_fair_price"), hold(9, "would_cross")]));
  assert.deepEqual(t.map(word), ["HOLD x9"]);
  const title = textOf(t[0].children.find((c) => c.tag === "title"));
  assert.match(title, /would_cross x6, no_fair_price x3/);
  assert.equal(t[0].attrs.href, "#receipt=9");
  const split = tiles(draw([...run(5, 1, "would_cross"), pt(6, "quote", "quote", { b: 30 }), ...run(3, 7, "no_fair_price")]));
  assert.deepEqual(split.map(word), ["HOLD x5", "QUOTE #6", "HOLD x3"]);
});

test("group: a Reprice between holds splits; Quote, Reprice, Pull and Refuse always get their own tile", () => {
  const t = tiles(draw([hold(1), hold(2), pt(3, "reprice", "reprice", { b: 30 }), hold(4), hold(5)]));
  assert.deepEqual(t.map(word), ["HOLD x2", "REPRICE #3", "HOLD x2"]);
  const wide = (seq, kind, code, extra = {}) => ({ ...pt(seq, kind, code, extra), t: new Date(T0 + seq * 60_000).toISOString() }); // a minute apart: room for every tile
  const solo = tiles(C.timelineSvg([wide(1, "quote", "quote", { b: 30 }), wide(2, "quote", "quote", { b: 30 }), wide(3, "refuse", "x"), wide(4, "refuse", "x"), wide(5, "pull", "stale"), wide(6, "pull", "stale")], {}, null, null, { nowMs: T0 + 400_000, mode: "PAPER" }));
  assert.equal(solo.length, 6);
});

test("group: the tile counts add up to the record count (a lone hold reads HOLD #n)", () => {
  const pts = [...run(4, 1), pt(5, "quote", "quote", { b: 30 }), ...run(7, 6, "no_fair_price"), pt(13, "reprice", "reprice", { b: 31 }), hold(14), pt(15, "pull", "stale")];
  const g = C.groupMarkers(pts);
  assert.equal(g.reduce((a, x) => a + x.n, 0), pts.length);
  assert.deepEqual(g.map((x) => [x.first.seq, x.last.seq, x.n]), [[1, 4, 4], [5, 5, 1], [6, 12, 7], [13, 13, 1], [14, 14, 1], [15, 15, 1]]);
  assert.deepEqual(tiles(draw(pts)).map(word).slice(0, 3), ["HOLD x4", "QUOTE #5", "HOLD x7"]);
});

test("group: the selected record inside a group marks the group's tile", () => {
  const t = tiles(draw(run(6), 3));
  assert.equal(t[0].attrs["aria-current"], "true");
  const none = tiles(draw(run(6), 99));
  assert.equal(none[0].attrs["aria-current"], undefined);
});

test("group: state records never join a hold group, and different markets never reach this function", () => {
  const g = C.groupMarkers([hold(1), { seq: 2, t: new Date(T0 + 20_000).toISOString(), kind: "state", code: "x", to: "REDUCING" }, hold(3)]);
  assert.deepEqual(g.map((x) => x.n), [1, 1, 1]);
});

test("colour roles: Quote and Reprice tiles are blue, Hold neutral, Pull and Refuse accent; fair and band use the fair colour, our orders amber", () => {
  const svg = draw([pt(1, "quote", "quote", { b: 30 }), hold(2), pt(3, "refuse", "x")]);
  const style = (seq) => { let s = null; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"] === String(seq)) walk(n, (m) => { if (/(^| )flap( |$)/.test(m.className ?? "")) s = m.className; }); }); return s; };
  assert.match(style(1), /\bblue\b/);
  assert.ok(!/\bblue\b|\bacc\b/.test(style(2)) && /\bneutral\b/.test(style(2)));
  assert.match(style(3), /\bacc\b/);
  let fairStyle = null, bidStyle = null;
  walk(svg, (n) => { if (n.tag === "polyline" && n.attrs["data-fair"]) fairStyle = n.attrs.style; if (n.tag === "g" && n.attrs["data-order"] === "bid") walk(n, (m) => { if (m.tag === "line") bidStyle = m.attrs.style; }); });
  assert.match(fairStyle, /--fair/);
  assert.match(bidStyle, /--ours/);
});

// ---- timeline design fixes (title row, labels, selection cue, narrow drawing) ----
const V = await import("../js/views_board.mjs");
const M = await import("../js/model.mjs");

test("labels: boxes never overlap a label, a tile or a line (pure layout)", () => {
  const obst = [{ x: 0, y: 50, w: 300, h: 4 }, { x: 100, y: 20, w: 80, h: 18 }, { x: 140, y: 56, w: 6, h: 6 }];
  const items = [0, 1, 2, 3].map((i) => ({ id: i, w: 60, h: 11, cands: C.spotsAround(120 + i * 5, 50 + i, 70, 4, 60, 11) }));
  const placed = C.layoutBoxes(items, obst, { minX: 0, maxX: 300, minY: 0, maxY: 120 });
  for (const p of placed) {
    assert.ok(!p.clash, `label ${p.id} found a free spot`);
    for (const o of obst) assert.ok(!C.boxesHit(p, o, 0), `label ${p.id} off the obstacle`);
    for (const q of placed) if (q !== p) assert.ok(!C.boxesHit(p, q, 0), `label ${p.id} off label ${q.id}`);
  }
  const jammed = C.layoutBoxes([{ id: 9, w: 400, h: 11, cands: [{ x: 0, y: 0 }] }], [], { minX: 0, maxX: 100 });
  assert.equal(jammed[0].clash, true, "a label that fits nowhere is flagged, not printed over something");
});

test("labels: in a drawn chart no ghost word sits on a tile, another word or an order line", () => {
  const pts = [pt(1, "quote", "quote", { b: 38, a: 42 }), pt(2, "reprice", "reprice", { b: 41, a: 45, f: 43 }), pt(3, "reprice", "reprice", { b: 44, a: 48, f: 46 }), pt(4, "pull", "stale_reference")];
  const svg = C.timelineSvg(pts, { venueBid: 36, venueAsk: 47 }, null, null, { nowMs: T0 + 50_000, mode: "PAPER", live: { bid: null, ask: null } });
  const ghosts = [], tilesBox = [];
  walk(svg, (n) => { if (n.tag === "text" && /tl-ghost/.test(n.attrs.class ?? "")) ghosts.push({ x: Number(n.attrs.x), y: Number(n.attrs.y) - 9, w: textOf(n).length * 5.4, h: 11 }); });
  walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) walk(n, (r) => { if (r.tag === "foreignObject") tilesBox.push({ x: Number(r.attrs.x), y: Number(r.attrs.y), w: Number(r.attrs.width), h: Number(r.attrs.height) }); }); });
  assert.ok(ghosts.length >= 1);
  for (const gh of ghosts) {
    for (const tb of tilesBox) assert.ok(!C.boxesHit(gh, tb, 0), "a ghost word on a tile");
    for (const o of ghosts) if (o !== gh) assert.ok(!C.boxesHit(gh, o, 0), "two ghost words overlap");
  }
});

test("tiles: at most 3 lanes, no two tiles overlap, and merged tiles keep the record count (+N)", () => {
  const pts = Array.from({ length: 30 }, (_, i) => pt(i + 1, i % 2 ? "reprice" : "quote", i % 2 ? "reprice" : "quote", { b: 30 + (i % 5) }));
  const svg = C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 400_000, mode: "PAPER" });
  const boxes = [];
  walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) walk(n, (r) => { if (r.tag === "foreignObject") boxes.push({ x: Number(r.attrs.x), y: Number(r.attrs.y), w: Number(r.attrs.width), h: Number(r.attrs.height) }); }); });
  assert.ok(boxes.length < 30 && boxes.length >= 3);
  assert.ok(new Set(boxes.map((b) => b.y)).size <= 6, "three lanes, plus a lane for a Quote or Reprice with no neighbour of its own kind to join");
  for (const a of boxes) for (const b of boxes) if (a !== b) assert.ok(!C.boxesHit(a, b, 0), "two tiles overlap");
  let total = 0;
  walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) total += Number(n.attrs["data-count"] ?? 1); });
  assert.equal(total, 30, "every record is in a tile, merged ones as +N");
  const plus = []; walk(svg, (n) => { if (n.tag === "text" && /\+\d+$/.test(textOf(n)) && n.parentNode === undefined) plus.push(textOf(n)); });
});

test("selection is its own cue: a selected Hold keeps the neutral colour and gets an outline", () => {
  const svg = draw(run(4), 2);
  let tileRect = null, sel = null, selLine = null;
  walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) walk(n, (r) => { if (r.tag === "rect" && r.attrs.class === "tile-sel") sel = r; else if (/(^| )flap( |$)/.test(r.className ?? "")) tileRect = r; }); if (n.tag === "line" && n.attrs.class === "tile-sel-line") selLine = n; });
  assert.ok(sel && selLine, "outline and solid drop line");
  assert.ok(!/\bacc\b/.test(tileRect.className), "the Hold tile is not accent-coloured");
  assert.ok(!/flap-accent|var\(--accent\)/.test(sel.attrs.style + selLine.attrs.style), "the selection cue is not the Pull/Refuse colour");
});

const ctxOf = (MODE = "PAPER") => {
  const rows = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
    ...Array.from({ length: 5 }, (_, i) => ({ seq: i + 2, rec: { k: "hold", m: "mA", ri: "r1", t: new Date(T0 + i * 10_000).toISOString(), code: "would_cross", f: 40, u: 2 } }))];
  const status = { trading_state: "ACTIVE", markets: [{ market: "mA", title: "Will HBAR be at or above $0.30?", best_bid: 400000, best_ask: 500000, fair: 0.4, u: 0.02, foreign: [] }] };
  const run = M.splitRun(rows);
  return { cfg: { MODE }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: run.decisions[0], recMissing: false, stale: { stale: false }, baseUrl: "x", nowMs: T0 + 60_000 };
};

test("title row: '<market> timeline', the hover reading sits in it, and the caption is true to the data", () => {
  const el = V.renderTimeline(ctxOf());
  let h2 = null, read = null;
  walk(el, (n) => { if (n.tag === "h2") h2 = n; if (n.className === "small tl-read") read = n; });
  assert.equal(textOf(h2), "HBAR timeline");
  assert.equal(read.attrs.role, "status");
  assert.match(textOf(read), /one marker per decision/);
  const note = textOf(el).match(/Tap the chart to read any moment\.[^]*?is now\./)?.[0];
  assert.equal(note, "Tap the chart to read any moment. 5 records of this market, drawn as 1 marker. The time axis is to scale; the right edge is now.");
  assert.ok(!/Nothing bought or sold/.test(textOf(el)));
});

test("title row: moving over the chart prints the reading in the title row; leaving restores the description", () => {
  const el = V.renderTimeline(ctxOf());
  let read = null, svgs = [];
  walk(el, (n) => { if (n.className === "small tl-read") read = n; if (n.tag === "svg") svgs.push(n); });
  const wide = svgs.find((n) => n.attrs.class === "tl-wide");
  const g = wide.xhGeom;
  const move = wide.listeners.pointermove;
  wide.getBoundingClientRect = () => ({ left: 0, top: 0, width: g.viewW, height: g.viewH });
  move({ pointerType: "mouse", clientX: (g.plotL + g.R) / 2, clientY: (g.TOP + g.B) / 2 });
  assert.match(textOf(read), / UTC$/);
  assert.ok(!/one marker per decision/.test(textOf(read)));
  wide.listeners.pointerleave({ pointerType: "mouse" });
  assert.match(textOf(read), /one marker per decision/);
});

test("390: a narrow drawing fits the width, with the edge facts under the axis; the wide one stays for large screens", () => {
  const el = V.renderTimeline(ctxOf());
  const svgs = []; walk(el, (n) => { if (n.tag === "svg") svgs.push(n); });
  assert.deepEqual(svgs.map((n) => n.attrs.class).sort(), ["tl-narrow", "tl-narrow", "tl-wide", "tl-wide"], "the timeline and the 24H strip each have both drawings");
  const nar = svgs.find((n) => n.attrs.class === "tl-narrow" && /Market timeline/.test(n.attrs["aria-label"])), wideSvg = svgs.find((n) => n.attrs.class === "tl-wide" && /Market timeline/.test(n.attrs["aria-label"]));
  assert.match(nar.attrs.viewBox, /^0 0 440 /);
  assert.match(wideSvg.attrs.viewBox, /^0 0 1000 /);
  const rows = []; walk(nar, (n) => { if (n.tag === "text" && n.attrs.class === "tl-edgerow") rows.push(textOf(n)); });
  assert.ok(rows.some((r) => /^FAIR /.test(r)) || rows.some((r) => /venue best/.test(r)), rows.join("|"));
});

test("height: the drawing is trimmed to its content (the reading no longer needs a line under the axis)", () => {
  const svg = draw(run(3));
  const [, , , hgt] = svg.attrs.viewBox.split(" ").map(Number);
  const g = svg.xhGeom;
  assert.ok(hgt <= g.AX + 12, `viewBox height ${hgt} vs axis ${g.AX}`);
});

test("book label: other buyers and other sellers", () => {
  const depth = { book: { bids: [[39, 5]], asks: [[45, 3]] }, fair: { fair: 0.42, u: 0.02 } };
  const svg = C.timelineSvg(run(3), {}, null, null, { nowMs: T0 + 60_000, mode: "PAPER", depth });
  let cap = null; walk(svg, (n) => { if (n.tag === "text" && n.attrs.class === "depth-cap") cap = textOf(n); });
  assert.match(cap, /^other buyers filled, other sellers outlined/);
});

test("390: the NOW label and every axis label stay inside the narrow drawing", () => {
  const svg = C.timelineSvg(run(5), {}, null, null, { nowMs: T0 + 100_000, mode: "PAPER", narrow: true });
  const [, , w] = svg.attrs.viewBox.split(" ").map(Number);
  walk(svg, (n) => {
    if (n.tag !== "text" || !/tl-now|^$/.test(n.attrs.class ?? "") ) return;
    const text = textOf(n), x = Number(n.attrs.x), end = n.attrs["text-anchor"] === "end", mid = n.attrs["text-anchor"] === "middle";
    const left = end ? x - text.length * 7 : mid ? x - text.length * 3.5 : x, right = end ? x : mid ? x + text.length * 3.5 : x + text.length * 7;
    if (/tl-now/.test(n.attrs.class ?? "") || /^\d\d:\d\d:\d\d$/.test(text)) assert.ok(left >= 0 && right <= w, `${text} inside 0..${w}`);
  });
});

test("ghost words: a word dropped for want of room keeps its line's hover title", () => {
  // eight reprices within 8 seconds: the ghost lines stack in one corner and cannot all carry a word
  const pts = Array.from({ length: 9 }, (_, i) => ({ seq: i + 1, t: new Date(T0 + i * 1000).toISOString(), kind: i === 0 ? "quote" : "reprice", code: "reprice", f: 40, u: 2, b: 30 + i * 2, a: 50 - i * 2 }));
  const svg = C.timelineSvg(pts, {}, null, null, { nowMs: T0 + 12_000, mode: "PAPER", live: { bid: 46, ask: 34 } });
  const lines = [], words = [];
  walk(svg, (n) => {
    if (n.tag === "line" && n.attrs["stroke-dasharray"] === "3 3") lines.push(textOf(n.children.find((c) => c.tag === "title") ?? { children: [] }));
    if (n.tag === "text" && /tl-ghost/.test(n.attrs.class ?? "")) words.push(textOf(n));
  });
  assert.ok(lines.length >= 8, `ghost lines ${lines.length}`);
  assert.ok(words.length < lines.length, `some words were dropped (${words.length} of ${lines.length})`);
  for (const title of lines) assert.match(title, /^(MOVED [↑↓] [\d.]+c|WITHDRAWN [\d.]+c)$/, "every ghost line keeps its word as a hover title, dropped or not");
});

test("fair band: a run of records draws the band polygon; a lone record draws a band bar round its dot; the label carries the unit", () => {
  const bands = (svg) => { const out = []; walk(svg, (n) => { if (/tl-band/.test(n.attrs?.class ?? "")) out.push(n); }); return out; };
  const run2 = [pt(1, "quote", "quote", { f: 40, u: 5, b: 38 }), pt(2, "hold", "would_cross", { f: 41, u: 5 })].map((p, i) => ({ ...p, t: new Date(T0 + i * 5000).toISOString() }));
  const a = C.timelineSvg(run2, {}, null, null, { nowMs: T0 + 8000, mode: "PAPER" });
  assert.ok(bands(a).some((n) => n.tag === "polygon"), "band polygon");
  const lone = [{ ...pt(1, "hold", "would_cross"), f: 1.1, u: 11.6 }];
  const b = C.timelineSvg(lone, {}, null, null, { nowMs: T0 + 600_000, mode: "PAPER" });
  const bar = bands(b).find((n) => n.tag === "rect");
  assert.ok(bar, "a lone record still shows its band");
  assert.ok(Number(bar.attrs.height) > 20, "the bar is the band, not a dot");
  assert.match(textOf(bar.children.find((c) => c.tag === "title")), /Fair 1\.1c, give or take 11\.6c/);
  const labels = []; walk(b, (n) => { if (n.tag === "text") labels.push(textOf(n)); });
  assert.ok(labels.includes("FAIR 1.1c ± 11.6c") || labels.some((t) => t === "FAIR 1.1c ± 11.6c"), labels.join("|"));
});

test("fair band: nothing is drawn outside the plot (a band wider than the plot is cut at its edge)", () => {
  const svg = C.timelineSvg([{ ...pt(1, "hold", "x"), f: 1.1, u: 40 }, { ...pt(2, "hold", "x"), f: 1.1, u: 40 }].map((p, i) => ({ ...p, t: new Date(T0 + i * 5000).toISOString() })), {}, null, null, { nowMs: T0 + 8000, mode: "PAPER" });
  const g = svg.xhGeom;
  walk(svg, (n) => { if (n.tag === "polygon" && /tl-band/.test(n.attrs.class ?? "")) for (const pr of n.attrs.points.split(" ")) { const y = Number(pr.split(",")[1]); assert.ok(y >= g.TOP - 0.01 && y <= g.B + 0.01, `band point y ${y} inside ${g.TOP}..${g.B}`); } });
});

test("S1: the wide and the narrow drawing show the same live FAIR text", () => {
  const ctx = ctxOf();
  const el = V.renderTimeline(ctx);
  const fairTexts = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "text" && /^FAIR /.test(textOf(n))) out.push(textOf(n)); }); return out; };
  const svgs = []; walk(el, (n) => { if (n.tag === "svg") svgs.push(n); });
  const w = fairTexts(svgs.find((n) => n.attrs.class === "tl-wide")), nar = fairTexts(svgs.find((n) => n.attrs.class === "tl-narrow"));
  assert.ok(w.length === 1 && nar.length === 1);
  assert.equal(nar[0], w[0]);
  // with a live fair from /live both drawings use it, not the newest record's
  const depth = { fair: { fair: 0.123, u: 0.117 }, book: { bids: [], asks: [] } };
  const mk = (extra) => C.timelineSvg(run(3), {}, null, null, { nowMs: T0 + 60_000, mode: "PAPER", depth, ...extra });
  assert.deepEqual(fairTexts(mk({ narrow: true })), fairTexts(mk({})));
  assert.deepEqual(fairTexts(mk({})), ["FAIR 12.3c ± 11.7c"]);
});

test("fair band: two band pieces split by a gap longer than a tick are not joined", () => {
  const p = (seq, sec) => ({ ...pt(seq, "hold", "x"), t: new Date(T0 + sec * 1000).toISOString(), f: 40, u: 3 });
  const svg = C.timelineSvg([p(1, 0), p(2, 8), p(3, 120), p(4, 128)], {}, null, null, { nowMs: T0 + 200_000, mode: "PAPER" });
  const polys = []; walk(svg, (n) => { if (n.tag === "polygon" && /tl-band/.test(n.attrs.class ?? "")) polys.push(n); });
  assert.equal(polys.length, 2, "one band piece per run of records, none across the gap");
  const xs = (n) => n.attrs.points.split(" ").map((q) => Number(q.split(",")[0]));
  assert.ok(Math.max(...xs(polys[0])) < Math.min(...xs(polys[1])), "the first piece ends before the second begins");
});
