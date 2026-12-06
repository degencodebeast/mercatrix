// Batch 6 A6: the markers are the board's flap letters ("QUOTE") and plain text beside them ("#208", "x163 +1 more").
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, min, kind, extra = {}) => ({ seq, t: new Date(T0 + min * 60_000).toISOString(), kind, code: kind, f: 40, u: 2, ...extra });
const all = (n0, pred) => { const out = []; walk(n0, (n) => { if (pred(n)) out.push(n); }); return out; };
const draw = (pts) => C.timelineSvg(pts, {}, null, null, { nowMs: Date.parse(pts[pts.length - 1].t) + 60_000, mode: "PAPER" });
const tileOf = (svg, seq) => all(svg, (n) => n.tag === "a" && n.attrs["data-tile"] === String(seq))[0];

test("A6: a single record is flap letters of its kind and its number as plain text", () => {
  const a = tileOf(draw([pt(208, 0, "quote", { b: 30 }), pt(214, 5, "hold"), pt(216, 9, "reprice", { b: 31 })]), 208);
  const fl = all(a, (n) => /(^| )flap( |$)/.test(n.className ?? ""))[0];
  assert.match(fl.className, /\bxs\b/, "the smallest size of the board's flap");
  assert.equal(fl.attrs["aria-label"], "QUOTE");
  assert.deepEqual(all(fl, (n) => /\btile\b/.test(n.className ?? "")).map(textOf), ["Q", "U", "O", "T", "E"]);
  assert.equal(textOf(all(a, (n) => n.className === "tile-rest")[0]), "#208");
  assert.equal(a.attrs["data-word"], "QUOTE #208");
});

test("A6: a grouped Hold keeps its count after the flap word, with '+N more' when merged", () => {
  const rests = (pts) => all(draw(pts), (n) => n.tag === "a" && n.attrs["data-tile"]).map((a) => textOf(all(a, (n) => n.className === "tile-rest")[0]));
  const pts = Array.from({ length: 40 }, (_, i) => pt(i + 1, i, i % 5 === 4 ? "reprice" : "hold", { b: 30 + (i % 7) }));
  assert.ok(rests(pts).some((r) => /^x\d+$/.test(r)), rests(pts).join("|"));
  const many = Array.from({ length: 30 }, (_, i) => pt(i + 1, i * 0.07, i % 2 ? "reprice" : "quote", { b: 30 + i }));
  assert.ok(rests(many).some((r) => /^#\d+ \+\d+ more$/.test(r)), rests(many).join("|"));
  const tiles = all(draw(pts), (n) => n.tag === "a" && n.attrs["data-tile"]);
  for (const a of tiles) assert.equal(a.attrs["data-word"], `${all(a, (n) => /(^| )flap( |$)/.test(n.className ?? ""))[0].attrs["aria-label"]} ${textOf(all(a, (n) => n.className === "tile-rest")[0])}`);
});

test("A6: the tile's box is as wide as its letters and its text: 14 units a letter, 6.8 a character, a gap and a pad", () => {
  const pts = [pt(1, 0, "quote", { b: 30 }), pt(2, 5, "pull", { code: "stale_reference" })];
  for (const a of all(draw(pts), (n) => n.tag === "a" && n.attrs["data-tile"])) {
    const fo = all(a, (n) => n.tag === "foreignObject")[0];
    const word = all(a, (n) => /(^| )flap( |$)/.test(n.className ?? ""))[0].attrs["aria-label"], rest = textOf(all(a, (n) => n.className === "tile-rest")[0]);
    assert.equal(Number(fo.attrs.width), +(word.length * 14 - 2 + 6 + rest.length * 6.8 + 4).toFixed(6));
  }
});

test("A6: Pull and Refuse are accent flaps, Quote and Reprice blue, Hold neutral; the flap component keeps its own look", () => {
  const svg = draw([pt(1, 0, "quote", { b: 30 }), pt(2, 5, "hold"), pt(3, 9, "pull", { code: "x" })]);
  const cls = (seq) => all(tileOf(svg, seq), (n) => /(^| )flap( |$)/.test(n.className ?? ""))[0].className;
  assert.match(cls(1), /\bblue\b/); assert.match(cls(2), /\bneutral\b/); assert.match(cls(3), /\bacc\b/);
  assert.match(css, /\.flap\.blue \.tile \{ color: var\(--flap-blue\); \}/);
});

test("A6: a thousand records still make a few tiles, none overlapping, each with its flap", () => {
  const pts = Array.from({ length: 5000 }, (_, i) => pt(i + 1, i * 0.05, i % 700 === 699 ? "reprice" : "hold", { b: 30 + (i % 3) }));
  const svg = draw(pts);
  const boxes = all(svg, (n) => n.tag === "foreignObject").map((f) => ({ x: Number(f.attrs.x), y: Number(f.attrs.y), w: Number(f.attrs.width), h: Number(f.attrs.height) }));
  assert.ok(boxes.length >= 2 && boxes.length < 40);
  for (const a of boxes) for (const b of boxes) if (a !== b) assert.ok(!C.boxesHit(a, b, 0));
  let total = 0; walk(svg, (n) => { if (n.tag === "a" && n.attrs["data-tile"]) total += Number(n.attrs["data-count"] ?? 1); });
  assert.equal(total, 5000);
});
