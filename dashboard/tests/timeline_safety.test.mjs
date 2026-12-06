// A Pull, Refuse or Halted marker is a safety event: it is never folded into another kind's "+N more". Only same-kind neighbours group; a Hold group counts Holds only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");
const M = await import("../js/model.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, sec, kind, extra = {}) => ({ seq, t: new Date(T0 + sec * 1000).toISOString(), kind, code: kind === "hold" ? "would_cross" : kind, f: 40, u: 2, ...extra });
const tilesOf = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) out.push(n); }); return out; };
const draw = (pts, o = {}) => C.timelineSvg(pts, {}, null, null, { nowMs: Date.parse(pts[pts.length - 1].t) + 5000, mode: "PAPER", ...o });
const kinds = (svg) => tilesOf(svg).map((a) => a.attrs["aria-label"]);

// Holds, a Pull, Holds, packed so the lanes are full: the Pull must still have its own tile
const crowded = (kind, extra = {}) => {
  const pts = [];
  let seq = 1;
  for (let i = 0; i < 40; i++) pts.push(pt(seq++, i * 3, i % 2 ? "reprice" : "quote", { b: 30 + (i % 9) })); // fills the three lanes
  pts.push(pt(seq++, 121, kind, extra));
  for (let i = 0; i < 40; i++) pts.push(pt(seq++, 125 + i, "hold", { b: 30 }));
  return pts;
};

for (const [kind, extra, word] of [["pull", {}, "Pull"], ["refuse", {}, "Refuse"], ["state", { to: "HALTED", code: "stale_ref" }, "state to HALTED"]]) {
  for (const narrow of [false, true]) {
    test(`a ${kind} among crowded tiles keeps its own tile (${narrow ? "390" : "1440"} drawing), and every record is counted`, () => {
      const pts = crowded(kind, extra);
      const svg = draw(pts, { narrow });
      assert.ok(kinds(svg).some((l) => l.toLowerCase().startsWith(word.toLowerCase())), `${word} tile in ${kinds(svg).join("|")}`);
      let total = 0; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) total += Number(n.attrs["data-count"] ?? 1); });
      assert.equal(total, pts.length, "every record is in a tile");
    });
  }
}

test("layoutTiles: a tile only merges into a tile of its own kind; one with no such neighbour opens a lane of its own", () => {
  const mk = (kind, seq, n = 1) => ({ first: { seq, kind }, last: { seq, kind }, n, kind, codeCount: new Map() });
  const tiles = [mk("quote", 1), mk("reprice", 2), mk("quote", 3), mk("hold", 4, 5), mk("pull", 5), mk("hold", 6, 5)];
  const { placed, lanes } = C.layoutTiles(tiles, () => 200, { L: 44, R: 800 }); // all at one time: they all collide
  for (const p of placed) for (const m of p.merged) assert.equal(m.kind, p.tile.kind, `${m.kind} folded into ${p.tile.kind}`);
  assert.ok(placed.some((p) => p.tile.kind === "pull" && p.extra === 0), "the Pull is its own tile");
  assert.ok(lanes >= 4, "an unmergeable tile opens a lane beyond the usual three");
});

test("a Hold group counts Holds only: its +N more never includes a Quote, Reprice, Pull or Refuse", () => {
  const svg = draw(crowded("pull"));
  const holdsInData = 40;
  let holdTotal = 0;
  for (const a of tilesOf(svg)) if (/^HOLD/.test(a.attrs["data-word"] ?? "")) holdTotal += Number(a.attrs["data-count"] ?? 1);
  assert.equal(holdTotal, holdsInData);
});

test("real fixture: the Pull #2093 tile exists in both drawings at any 'now', and no Hold tile swallows it", () => {
  const rows = JSON.parse(readFileSync(new URL("./fixtures/paper_records_real.json", import.meta.url), "utf8"));
  const run = M.splitRun(rows);
  const m = run.decisions.find((d) => d.rec.m.startsWith("01a21f34")).rec.m;
  const p = M.timelinePoints(run.decisions, run.states, m);
  const last = Date.parse(p[p.length - 1].t);
  for (const extra of [5000, 600_000, 3_600_000, 7_200_000]) for (const narrow of [false, true]) {
    const svg = draw(p, { nowMs: last + extra, narrow });
    assert.ok(tilesOf(svg).some((a) => a.attrs["data-word"] === "PULL #2093"), `PULL #2093 at +${extra} ms, narrow ${narrow}: ${tilesOf(svg).map((a) => a.attrs["data-word"]).join("|")}`);
    let total = 0; for (const a of tilesOf(svg)) total += Number(a.attrs["data-count"] ?? 1);
    assert.equal(total, p.length);
  }
});

test("every market of the real fixture shows every Pull and Refuse as its own tile, at any 'now'", () => {
  const rows = JSON.parse(readFileSync(new URL("./fixtures/paper_records_real.json", import.meta.url), "utf8"));
  const run = M.splitRun(rows);
  for (const m of new Set(run.decisions.map((d) => d.rec.m))) {
    const p = M.timelinePoints(run.decisions, run.states, m);
    const want = p.filter((x) => x.kind === "pull" || x.kind === "refuse").length;
    const last = Date.parse(p[p.length - 1].t);
    for (const narrow of [false, true]) {
      const svg = draw(p, { nowMs: last + 7_200_000, narrow });
      const got = tilesOf(svg).filter((a) => /^(PULL|REFUSE)/.test(a.attrs["data-word"] ?? "")).reduce((x, a) => x + Number(a.attrs["data-count"] ?? 1), 0);
      assert.equal(got, want, `${m.slice(0, 8)} narrow ${narrow}`);
    }
  }
});

test("the 24H strip: a stretch with a Pull is red and its dot opens the Pull, not a newer Hold", () => {
  const NOW = Date.parse("2026-12-06T12:00:00Z");
  const mk = (seq, min, kind) => ({ seq, t: new Date(NOW - min * 60_000).toISOString(), kind });
  const b = C.dayBuckets([mk(1, 100, "hold"), mk(2, 99, "pull"), mk(3, 98, "hold")], NOW, 96);
  assert.equal(b.length, 1);
  assert.equal(b[0].role, "red");
  assert.equal(b[0].open.seq, 2, "the dot opens the newest record of the worst kind");
  const svg = C.dayStripSvg([mk(1, 100, "hold"), mk(2, 99, "pull"), mk(3, 98, "hold")], { nowMs: NOW });
  let href = null; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-dot"]) href = n.attrs.href; });
  assert.equal(href, "#receipt=2");
});
