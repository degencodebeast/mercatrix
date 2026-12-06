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
const boxOf = (a) => { let b = null; walk(a, (r) => { if (!b && r.tag === "rect" && !/tile-sel/.test(r.attrs.class ?? "")) b = { x: Number(r.attrs.x), y: Number(r.attrs.y), w: Number(r.attrs.width), h: Number(r.attrs.height) }; }); return b; };

test("real: the fixture is real size", () => {
  assert.ok(rows.length >= 3500);
  assert.ok(run.decisions.length >= 3000);
  assert.ok(markets.length >= 2);
});

for (const narrow of [false, true]) {
  test(`real (${narrow ? "390 px drawing" : "wide drawing"}): every market has at most 3 lanes, about 30 tiles at most, a bounded height, no overlap, and every record is in a tile`, () => {
    for (const m of markets) {
      const pts = M.timelinePoints(run.decisions, run.states, m);
      const svg = draw(pts, { narrow });
      const tiles = tilesOf(svg), boxes = tiles.map(boxOf);
      assert.ok(tiles.length <= 30, `${m}: ${tiles.length} tiles`);
      assert.ok(new Set(boxes.map((b) => b.y)).size <= 3, `${m}: lanes`);
      const h = Number(svg.attrs.viewBox.split(" ")[3]);
      assert.ok(h <= 300, `${m}: viewBox height ${h}`);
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
  const word = textOf(tiles[0].children.find((c) => c.tag === "text"));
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
  assert.ok(lanes <= 3);
  assert.equal(placed.reduce((s, p) => s + p.tile.n + p.extra, 0), 12);
  assert.ok(placed.some((p) => p.extra > 0), "some tiles merged");
  const boxes = placed.map((p) => ({ x: p.left, y: p.lane * 22, w: p.w, h: 18 }));
  for (const a of boxes) for (const b of boxes) if (a !== b) assert.ok(!C.boxesHit(a, b, 0));
});
