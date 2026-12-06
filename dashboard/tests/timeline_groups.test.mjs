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
const word = (a) => textOf(a.children.find((c) => c.tag === "text")); // the tile text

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

test("group: a code change splits the run", () => {
  const t = tiles(draw([...run(5, 1, "would_cross"), ...run(3, 6, "no_fair_price")]));
  assert.deepEqual(t.map(word), ["HOLD x5", "HOLD x3"]);
  assert.deepEqual(t.map((a) => a.attrs.href), ["#receipt=5", "#receipt=8"]);
});

test("group: a Reprice between holds splits; Quote, Reprice, Pull and Refuse always get their own tile", () => {
  const t = tiles(draw([hold(1), hold(2), pt(3, "reprice", "reprice", { b: 30 }), hold(4), hold(5)]));
  assert.deepEqual(t.map(word), ["HOLD x2", "REPRICE #3", "HOLD x2"]);
  const solo = tiles(draw([pt(1, "quote", "quote", { b: 30 }), pt(2, "quote", "quote", { b: 30 }), pt(3, "refuse", "x"), pt(4, "refuse", "x"), pt(5, "pull", "stale"), pt(6, "pull", "stale")]));
  assert.equal(solo.length, 6);
});

test("group: the tile counts add up to the record count (a lone hold reads HOLD #n)", () => {
  const pts = [...run(4, 1), pt(5, "quote", "quote", { b: 30 }), ...run(7, 6, "no_fair_price"), hold(13), pt(14, "pull", "stale")];
  const g = C.groupMarkers(pts);
  assert.equal(g.reduce((a, x) => a + x.n, 0), pts.length);
  assert.deepEqual(tiles(draw(pts)).map(word), ["HOLD x4", "QUOTE #5", "HOLD x7", "HOLD #13", "PULL #14"].map((x) => x));
  assert.deepEqual(g.map((x) => [x.first.seq, x.last.seq, x.n]), [[1, 4, 4], [5, 5, 1], [6, 12, 7], [13, 13, 1], [14, 14, 1]]);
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
  const style = (seq) => { let s = null; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"] === String(seq)) walk(n, (m) => { if (m.tag === "rect") s = m.attrs.style; }); }); return s; };
  assert.match(style(1), /--flap-blue/);
  assert.ok(!/--flap-blue|--flap-accent/.test(style(2)));
  assert.match(style(3), /--flap-accent/);
  let fairStyle = null, bidStyle = null;
  walk(svg, (n) => { if (n.tag === "polyline" && n.attrs["data-fair"]) fairStyle = n.attrs.style; if (n.tag === "g" && n.attrs["data-order"] === "bid") walk(n, (m) => { if (m.tag === "line") bidStyle = m.attrs.style; }); });
  assert.match(fairStyle, /--fair/);
  assert.match(bidStyle, /--ours/);
});
