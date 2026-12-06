// Batch 6, A3: our standing order is a brown filled chip ON its line at the right end ("OUR BID 28c") with an age chip ("6m"), as the design.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const pt = (seq, min, kind, extra = {}) => ({ seq, t: new Date(T0 + min * 60_000).toISOString(), kind, ...extra });
const pts = [pt(1, 0, "quote", { f: 33, u: 5, b: 25, a: 31, code: "quote" }), pt(2, 30, "reprice", { f: 33, u: 5, b: 28, a: 31, code: "quote" })];
const NOW = T0 + 36 * 60_000;
const draw = (o = {}, venue = {}) => C.timelineSvg(pts, venue, null, null, { nowMs: NOW, mode: "PAPER", ...o });
const all = (svg, pred) => { const out = []; walk(svg, (n) => { if (pred(n)) out.push(n); }); return out; };
const chipRects = (svg, cls) => all(svg, (n) => n.tag === "rect" && n.attrs.class === cls);

test("A3: OUR BID 28c is a brown chip with a 6m age chip beside it; no edge text for our order", () => {
  const svg = draw();
  const texts = all(svg, (n) => n.tag === "text").map(textOf);
  assert.ok(texts.includes("OUR BID 28c") && texts.includes("6m"), texts.join("|"));
  assert.ok(!texts.some((t) => /^OUR BID .* · /.test(t)), "the old edge text is gone");
  const [chip] = chipRects(svg, "tl-chip tl-chip-ours"), [age] = chipRects(svg, "tl-chip tl-chip-age");
  assert.ok(chip && age);
  assert.ok(Number(chip.attrs.x) + Number(chip.attrs.width) <= Number(age.attrs.x), "the age chip follows the order chip");
});

test("A3: the chip is centred on our bid line and ends inside the plot, left of the NOW edge", () => {
  const bidOnly = [pt(1, 0, "quote", { f: 33, u: 5, b: 25, code: "quote" }), pt(2, 30, "reprice", { f: 33, u: 5, b: 28, code: "quote" })];
  const svg = C.timelineSvg(bidOnly, {}, null, null, { nowMs: NOW, mode: "PAPER" }), g = svg.xhGeom;
  const [chip] = chipRects(svg, "tl-chip tl-chip-ours"), [age] = chipRects(svg, "tl-chip tl-chip-age");
  const yBid = g.TOP + ((g.lo + g.range - 28) / g.range) * g.H;
  assert.ok(Math.abs(Number(chip.attrs.y) + Number(chip.attrs.height) / 2 - yBid) < 0.6);
  assert.ok(Number(age.attrs.x) + Number(age.attrs.width) <= g.R);
});

test("A3: an ask chip does not sit on the bid chip when the two lines are close", () => {
  const svg = draw({}, {});
  const rects = chipRects(svg, "tl-chip tl-chip-ours");
  assert.equal(rects.length, 2);
  const [a, b] = rects.map((r) => ({ y: Number(r.attrs.y), h: Number(r.attrs.height), x: Number(r.attrs.x), w: Number(r.attrs.width) }));
  assert.ok(a.y + a.h <= b.y || b.y + b.h <= a.y, "the chips do not overlap");
});

test("A3: the narrow drawing keeps the edge rows (no room for chips)", () => {
  const texts = all(draw({ narrow: true }), (n) => n.tag === "text").map(textOf);
  assert.ok(texts.includes("OUR BID 28c · 6m"));
});

test("A3: the chip is brown (our order's colour) with dark text; the age chip is outlined", () => {
  assert.match(css, /svg \.tl-chip-ours \{[^}]*fill: var\(--ours\)/);
  assert.match(css, /svg \.tl-chip-age \{[^}]*stroke: var\(--ours\)/);
});
