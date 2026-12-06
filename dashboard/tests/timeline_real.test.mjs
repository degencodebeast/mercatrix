// Ticket 34: the timeline on REAL-size PAPER records (3711 records, one market with 2637 Holds whose codes alternate every record).
// The fixture is a trimmed copy of a real PAPER run (record fields the dashboard reads; no free text).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");
const rows = JSON.parse(readFileSync(new URL("./fixtures/paper_records_real.json", import.meta.url), "utf8"));
const run = M.splitRun(rows);
const markets = [...new Set(run.decisions.map((d) => d.rec.m))];
const draw = (pts, opts = {}) => C.timelineSvg(pts, {}, null, null, { nowMs: Date.parse(pts[pts.length - 1].t) + 5000, mode: "PAPER", ...opts });
const tilesOf = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) out.push(n); }); return out; };
const boxOf = (a) => { let b = null; walk(a, (r) => { if (!b && r.tag === "foreignObject") b = { x: Number(r.attrs.x), y: Number(r.attrs.y), w: Number(r.attrs.width), h: Number(r.attrs.height) }; }); return b; };

test("real: the fixture is real size", () => {
  assert.ok(rows.length >= 3500);
  assert.ok(run.decisions.length >= 3000);
  assert.ok(markets.length >= 2);
});

for (const narrow of [false, true]) {
  test(`real (${narrow ? "390 px drawing" : "wide drawing"}): every market has a bounded number of lanes (3, plus one for each tile that has no neighbour of its kind to join), about 30 tiles at most, a bounded height, no overlap, and every record is in a tile`, () => {
    for (const m of markets) {
      const pts = M.timelinePoints(run.decisions, run.states, m);
      const svg = draw(pts, { narrow });
      const tiles = tilesOf(svg), boxes = tiles.map(boxOf);
      assert.ok(tiles.length <= 30, `${m}: ${tiles.length} tiles`);
      assert.ok(new Set(boxes.map((b) => b.y)).size <= 6, `${m}: lanes`);
      const h = Number(svg.attrs.viewBox.split(" ")[3]);
      assert.ok(h <= 420, `${m}: viewBox height ${h}`); // a lane more than three is a tile with no neighbour of its kind to join
      for (const a of boxes) for (const b of boxes) if (a !== b) assert.ok(!C.boxesHit(a, b, 0), `${m}: two tiles overlap`);
      const total = tiles.reduce((s, a) => s + Number(a.attrs["data-count"] ?? 1), 0);
      assert.equal(total, pts.length, `${m}: tile records add up to the records`);
    }
  });
}

test("real: 2637 Holds whose codes alternate every record are ONE tile, with the codes and counts in its hover and a click on the newest", () => {
  const big = markets.map((m) => ({ m, pts: M.timelinePoints(run.decisions, run.states, m) })).sort((a, b) => b.pts.length - a.pts.length)[0];
  const holds = big.pts.filter((p) => p.kind === "hold");
  let changes = 0; for (let i = 1; i < holds.length; i++) if (holds[i].code !== holds[i - 1].code) changes++;
  assert.ok(holds.length > 2000 && changes > holds.length * 0.9, "the real Holds alternate their code almost every record");
  const tiles = tilesOf(draw(big.pts));
  assert.equal(tiles.length, 1);
  const word = tiles[0].attrs["data-word"];
  assert.equal(word, `HOLD x${big.pts.length}`);
  const title = textOf(tiles[0].children.find((c) => c.tag === "title"));
  for (const [code, n] of [...new Set(holds.map((h) => h.code))].map((c) => [c, holds.filter((h) => h.code === c).length])) assert.ok(title.includes(`${code} x${n}`), `${code} x${n} in the hover`);
  assert.equal(tiles[0].attrs.href, `#receipt=${big.pts[big.pts.length - 1].seq}`);
});

test("real: drawing every market is fast enough to redraw each poll", () => {
  const t0 = Date.now();
  for (const m of markets) draw(M.timelinePoints(run.decisions, run.states, m));
  assert.ok(Date.now() - t0 < 3000, `${Date.now() - t0} ms`);
});

test("merge: tiles that fit no lane merge into the nearest tile as +N (pure layout)", () => {
  const tiles = Array.from({ length: 12 }, (_, i) => ({ first: { seq: i }, last: { seq: i }, n: 1, kind: "reprice", code: "r", codeCount: new Map([["r", 1]]) }));
  const { placed, lanes } = C.layoutTiles(tiles, (t) => 100 + t.last.seq * 5, { L: 44, R: 800 });
  assert.ok(lanes <= 4, "three lanes plus at most one for a tile with no neighbour of its kind");
  assert.equal(placed.reduce((s, p) => s + p.tile.n + p.extra, 0), 12);
  assert.ok(placed.some((p) => p.extra > 0), "some tiles merged");
  const boxes = placed.map((p) => ({ x: p.left, y: p.lane * 22, w: p.w, h: 18 }));
  for (const a of boxes) for (const b of boxes) if (a !== b) assert.ok(!C.boxesHit(a, b, 0));
});

// A property test (deterministic generator): random tile sets, wide and narrow, with big Hold counts. No two tiles of a lane overlap, every tile stays
// inside the plot, a tile merges only into its own kind (all Holds: at most 3 lanes), and every record is counted once.
test("property: +N merging never overlaps or leaves the plot (400 random sets per width, up to 600 tiles, Hold counts up to 3000)", () => {
  let seed = 12345;
  const rnd = () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
  const hit = (a, b) => a.left < b.left + b.w && b.left < a.left + a.w;
  for (const [L, R] of [[44, 800], [36, 424]]) {
    for (let k = 0; k < 400; k++) {
      const n = 3 + Math.floor(rnd() * 600);
      const tiles = Array.from({ length: n }, (_, i) => {
        const kind = rnd() < 0.5 ? "hold" : ["reprice", "pull", "refuse", "quote"][Math.floor(rnd() * 4)];
        const cnt = kind === "hold" ? 1 + Math.floor(rnd() * 3000) : 1;
        return { first: { seq: i }, last: { seq: i + cnt }, n: cnt, kind, code: "c", codeCount: new Map([["c", cnt]]) };
      });
      const clustered = rnd() < 0.5;
      const xs = tiles.map(() => (clustered ? L + rnd() * 120 : L + rnd() * (R - L))).sort((a, b) => a - b);
      const idx = new Map(tiles.map((tt, i) => [tt, xs[i]]));
      const { placed, lanes } = C.layoutTiles(tiles, (tt) => idx.get(tt), { L, R });
      for (const p of placed) for (const mg of p.merged) assert.equal(mg.kind, p.tile.kind, "a tile merges only into its own kind");
      if (tiles.every((x) => x.kind === "hold")) assert.ok(lanes <= 3, `lanes ${lanes}`);
      assert.equal(placed.reduce((s, p) => s + p.tile.n + p.extra, 0), tiles.reduce((s, x) => s + x.n, 0), "every record is counted once");
      for (const p of placed) assert.ok(p.left >= L - 0.01 && p.left + p.w <= R + 0.01, `inside the plot (L=${L}, left=${p.left}, w=${p.w})`);
      for (let i = 0; i < placed.length; i++) for (let j = i + 1; j < placed.length; j++) if (placed[i].lane === placed[j].lane) assert.ok(!hit(placed[i], placed[j]), `overlap in a lane (L=${L}, n=${n}, clustered=${clustered})`);
    }
  }
});

test("a big +N is abbreviated: +1.7k, +999, +12k", () => {
  assert.equal(C.plusText(1720), "+1.7k");
  assert.equal(C.plusText(999), "+999");
  assert.equal(C.plusText(12000), "+12k");
  assert.equal(C.plusText(1000), "+1k");
});

test("fair line: a dot per record only while there are few; the big real market draws the thin line and band, not 2000 dots", () => {
  const dots = (svg) => { let k = 0; walk(svg, (n) => { if (n.tag === "circle" && n.attrs.class === "tl-fairdot") k++; }); return k; };
  const big = markets.map((m) => M.timelinePoints(run.decisions, run.states, m)).sort((a, b) => b.length - a.length)[0];
  const svg = draw(big);
  assert.equal(dots(svg), 0, "no per-record dots on thousands of records");
  let line = 0, band = 0;
  walk(svg, (n) => { if (n.tag === "polyline" && n.attrs["data-fair"]) { line++; assert.equal(Number(n.attrs["stroke-width"]), 1.5, "thin line"); } if (n.tag === "polygon" && /tl-band/.test(n.attrs.class ?? "")) band++; });
  assert.ok(line >= 1 && band >= 1, "the fair line and its band are drawn");
  const few = big.slice(0, 20);
  assert.equal(dots(draw(few)), few.filter((p) => typeof p.f === "number").length, "few records keep their dots");
});

test("big Hold tile: its time span shows under it, from the records' own times, clear of every tile", () => {
  const big = markets.map((m) => M.timelinePoints(run.decisions, run.states, m)).sort((a, b) => b.length - a.length)[0];
  const svg = draw(big);
  const spans = []; walk(svg, (n) => { if (n.tag === "text" && n.attrs.class === "tl-span") spans.push({ text: textOf(n), x: Number(n.attrs.x), y: Number(n.attrs.y) }); });
  assert.equal(spans.length, 1);
  const hhmm = (t) => t.slice(11, 16);
  assert.equal(spans[0].text, `${hhmm(big[0].t)} to ${hhmm(big[big.length - 1].t)}`);
  const boxes = tilesOf(svg).map(boxOf);
  const sb = { x: spans[0].x - spans[0].text.length * 2.8, y: spans[0].y - 9, w: spans[0].text.length * 5.6, h: 11 };
  for (const b of boxes) assert.ok(!C.boxesHit(sb, b, 0), "the span meets no tile");
  // the busy market with several Hold tiles: each span only under a tile of 10+ records, and none meets another tile
  const mid = markets.map((m) => M.timelinePoints(run.decisions, run.states, m)).sort((a, b) => b.length - a.length)[1];
  const svg2 = draw(mid), tb = tilesOf(svg2).map(boxOf);
  walk(svg2, (n) => { if (n.tag === "text" && n.attrs.class === "tl-span") { const t = textOf(n); const b = { x: Number(n.attrs.x) - t.length * 2.8, y: Number(n.attrs.y) - 9, w: t.length * 5.6, h: 11 }; for (const x of tb) assert.ok(!C.boxesHit(b, x, 0), `span ${t} meets a tile`); } });
});

test("small Hold groups show no span", () => {
  const pts = Array.from({ length: 4 }, (_, i) => ({ seq: i + 1, t: new Date(Date.parse("2026-12-05T14:00:00Z") + i * 60_000).toISOString(), kind: "hold", code: "x", f: 40, u: 2 }));
  let n = 0; walk(draw(pts), (x) => { if (x.attrs?.class === "tl-span") n++; });
  assert.equal(n, 0);
});

test("G: a merged tile reads '+165 more' (and '+1.7k more' when big), never a bare '+165'; the exact count is in the hover", () => {
  const pts = Array.from({ length: 30 }, (_, i) => ({ seq: i + 1, t: new Date(Date.parse("2026-12-05T14:00:00Z") + i * 4000).toISOString(), kind: i % 2 ? "reprice" : "quote", code: "r", f: 40, u: 2, b: 30 + i }));
  const svg = draw(pts);
  const words = []; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) { words.push(n.attrs["data-word"]); } });
  assert.ok(words.some((w) => / \+\d+ more$/.test(w)), words.join("|"));
  assert.ok(!words.some((w) => /\+\d+$/.test(w)), "no bare +N");
  const big = [{ seq: 1, t: "2026-12-05T14:00:00Z", kind: "quote", code: "q", f: 40, u: 2 }, ...Array.from({ length: 9000 }, (_, i) => ({ seq: i + 2, t: new Date(Date.parse("2026-12-05T14:00:01Z") + i * 10).toISOString(), kind: i % 2 ? "pull" : "refuse", code: "x" }))];
  const w2 = []; walk(draw(big), (n) => { if (n.tag === "a" && n.attrs["data-tile"]) w2.push(n.attrs["data-word"]); });
  assert.ok(w2.some((w) => /\+\d+(\.\d)?k more$/.test(w)), w2.join("|"));
  let title = ""; walk(draw(big), (n) => { if (n.tag === "title" && /exactly/.test(textOf(n))) title = textOf(n); });
  assert.match(title, /\(\d+ exactly\)/);
});

test("drop lines are drawn BEHIND every tile and span (the selected line never cuts a tile word)", () => {
  for (const narrow of [false, true]) {
    const big = markets.map((m) => M.timelinePoints(run.decisions, run.states, m)).sort((a, b) => b.length - a.length)[1]; // the 841-record market: several lanes
    const sel = big.find((p) => p.kind === "reprice") ?? big[0];
    const svg = C.timelineSvg(big, {}, null, sel.seq, { nowMs: Date.parse(big[big.length - 1].t) + 5000, mode: "PAPER", narrow });
    const order = svg.children.map((c) => (c.attrs?.class === "tile-drop" || c.attrs?.class === "tile-sel-line" ? "line" : c.tag === "a" && c.attrs?.["data-tile"] ? "tile" : c.attrs?.class === "tl-span" ? "span" : "other"));
    const lastLine = order.lastIndexOf("line"), firstTile = order.indexOf("tile"), firstSpan = order.indexOf("span");
    assert.ok(lastLine >= 0 && firstTile > lastLine, `every drop line precedes every tile (${narrow ? "narrow" : "wide"})`);
    if (firstSpan >= 0) assert.ok(firstSpan > order.lastIndexOf("tile"), "spans after the tiles");
    assert.ok(order.includes("line") && svg.children.some((c) => c.attrs?.class === "tile-sel-line"), "the selected solid line exists");
    // a line sits in no tile anchor, so a click on a tile never lands on a line
    for (const t of svg.children.filter((c) => c.tag === "a")) walk(t, (n) => assert.ok(n.attrs?.class !== "tile-sel-line" && n.attrs?.class !== "tile-drop"));
  }
});
