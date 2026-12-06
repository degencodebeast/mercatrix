// Batch 6 B4: the 24H strip: one dot per stretch of time over the last 24 hours, blue for quote and reprice, grey for hold, red for pull, refuse and halted;
// a click opens the newest record of the dot. A real run has thousands of records, so the dots stand for buckets, never one per record.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const C = await import("../js/charts.mjs");
const M = await import("../js/model.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const NOW = Date.parse("2026-12-06T12:00:00Z");
const H = 3_600_000;
const pt = (seq, hoursAgo, kind, extra = {}) => ({ seq, t: new Date(NOW - hoursAgo * H).toISOString(), kind, ...extra });
const all = (svg, pred) => { const out = []; walk(svg, (n) => { if (pred(n)) out.push(n); }); return out; };

test("dayBuckets: records go into 96 stretches of 15 minutes; a stretch keeps its worst kind and its newest record", () => {
  const pts = [pt(1, 5, "hold"), pt(2, 5, "quote"), pt(3, 5, "hold"), pt(4, 2, "hold"), pt(5, 2, "pull"), pt(6, 30, "hold")];
  const b = C.dayBuckets(pts, NOW, 96);
  assert.equal(b.length, 2, "the record 30 hours ago is outside the 24 hours");
  const first = b.find((x) => x.newest.seq === 3), second = b.find((x) => x.newest.seq === 5);
  assert.equal(first.n, 3); assert.equal(first.role, "blue", "a quote outranks a hold");
  assert.equal(second.n, 2); assert.equal(second.role, "red", "a pull outranks a hold");
});

test("dayBuckets: refuse and a state record (halted) are red; reprice is blue; only holds are grey", () => {
  const role = (k, extra) => C.dayBuckets([pt(1, 1, k, extra)], NOW, 96)[0].role;
  assert.equal(role("refuse"), "red"); assert.equal(role("state", { to: "HALTED" }), "red"); assert.equal(role("reprice"), "blue"); assert.equal(role("hold"), "grey");
});

test("dayBuckets: thousands of records give at most one dot per stretch", () => {
  const pts = Array.from({ length: 5000 }, (_, i) => pt(i + 1, (i / 5000) * 24, "hold"));
  const b = C.dayBuckets(pts, NOW, 96);
  assert.ok(b.length <= 96);
  assert.equal(b.reduce((a, x) => a + x.n, 0), 5000);
});

test("the strip draws one dot per bucket, coloured by its role, linking to the receipt of its newest record; the hover says how many", () => {
  const pts = [pt(10, 5, "quote"), pt(11, 3, "hold"), pt(12, 1, "pull")];
  const picked = [];
  const svg = C.dayStripSvg(pts, { nowMs: NOW, onPick: (q) => picked.push(q) });
  const dots = all(svg, (n) => n.tag === "a" && n.attrs["data-dot"]);
  assert.deepEqual(dots.map((d) => d.attrs.href), ["#receipt=10", "#receipt=11", "#receipt=12"]);
  assert.deepEqual(dots.map((d) => d.attrs["data-role"]), ["blue", "grey", "red"]);
  assert.match(textOf(all(dots[0], (n) => n.tag === "title")[0]), /1 record.*#10/);
  dots[1].listeners.click();
  assert.deepEqual(picked, [11]);
});

test("the strip says 24H, ticks the 6-hour marks of the clock inside the window, and NOW at the right end", () => {
  const svg = C.dayStripSvg([pt(1, 1, "hold")], { nowMs: NOW });
  const t = all(svg, (n) => n.tag === "text").map(textOf);
  assert.ok(t.includes("24H") && t.includes("NOW"));
  assert.deepEqual(t.filter((x) => /^\d\d:00$/.test(x)), ["12:00", "18:00", "00:00", "06:00"], "from the left end (12:00 yesterday); the 12:00 at the right end is NOW");
});

test("the legend reads as the design: '24H · click a dot to open its receipt', then the three colours", () => {
  const leg = C.dayLegend();
  assert.match(textOf(leg), /^24H · click a dot to open its receipt\s*quote, reprice\s*hold\s*pull, refuse, halted$/);
  assert.match(css, /\.day-dot\.blue \{[^}]*var\(--fair\)/);
  assert.match(css, /\.day-dot\.red \{[^}]*var\(--accent\)/);
});

test("the narrow strip fits 440 units with fewer, wider stretches; no record is lost", () => {
  const pts = Array.from({ length: 300 }, (_, i) => pt(i + 1, (i / 300) * 24, i % 50 === 0 ? "reprice" : "hold"));
  const svg = C.dayStripSvg(pts, { nowMs: NOW, narrow: true });
  assert.equal(svg.attrs.viewBox.split(" ")[2], "440");
  const dots = all(svg, (n) => n.tag === "a" && n.attrs["data-dot"]);
  assert.ok(dots.length <= 48);
  assert.equal(dots.reduce((a, d) => a + Number(d.attrs["data-count"]), 0), 300);
});

test("the strip is empty-safe: no records in 24 hours gives the axis and no dots", () => {
  const svg = C.dayStripSvg([pt(1, 40, "hold")], { nowMs: NOW });
  assert.equal(all(svg, (n) => n.tag === "a").length, 0);
  assert.ok(all(svg, (n) => n.tag === "text").map(textOf).includes("24H"));
});

test("a clock mark close to NOW gives its word to NOW (no two words on one spot)", () => {
  const soon = Date.parse("2026-12-06T06:48:00Z"); // 06:00 is 48 minutes before: about 27 units from NOW
  const svg = C.dayStripSvg([pt(1, 1, "hold")], { nowMs: soon });
  const t = all(svg, (n) => n.tag === "text").map(textOf);
  assert.ok(!t.includes("06:00") && t.includes("NOW"));
  assert.ok(all(svg, (n) => n.tag === "line" && n.attrs.class === "day-tick").length >= 4, "the tick itself stays");
});
