// 12f layout pins read from style.css: the scene 1 fold at 1440x900.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");

test("fold: the why sentence is 24-26 px so the timeline axis stays inside 900 px", () => {
  const m = /^\.why \{[^}]*font-size:\s*(\d+)px/m.exec(css);
  assert.ok(m, ".why rule has a font-size");
  const px = Number(m[1]);
  assert.ok(px >= 24 && px <= 26, `.why font-size is ${px}px, expected 24-26`);
});

// 390 px: the rules inside every `@media (max-width: 639px)` block, joined.
const mobile = [...css.matchAll(/@media \(max-width: 639px\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}/g)].map((m) => m[1]).join("\n");
const rule = (sel) => new RegExp(`${sel.replace(/[.*+?^${}()|[\]\\>]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(mobile)?.[1] ?? "";

test("390: the nav wraps on its own row so What this proves does not cover Markets", () => {
  const r = rule(".hdr-row.r2 .nav");
  assert.match(r, /flex:\s*1 1 100%/);
  assert.match(r, /flex-wrap:\s*wrap/);
  assert.match(r, /overflow-x:\s*visible/);
});

test("390: the timeline keeps its drawn width and scrolls inside its box", () => {
  assert.match(rule(".scroll > svg"), /min-width:\s*1000px/);
});

test("390: ladder text is enlarged so the drawing, scaled to fit, stays readable and uncut", () => {
  assert.match(rule(".ladder svg text"), /font-size:\s*14px/);
  assert.equal(rule(".ladder svg"), "");
});

test("ladder: a fair label near 0c stays inside the viewBox", async () => {
  const { installFakeDom } = await import("./helpers.mjs");
  installFakeDom();
  const { ladderSvg } = await import("../js/charts.mjs");
  const svg = ladderSvg({ fair: 1.1, u: 7.5, foreign: [], title: "t", market: "m" });
  const [, , , h] = svg.attrs.viewBox.split(" ").map(Number);
  assert.ok(h >= 292, `viewBox height ${h} cuts the give-or-take label at y ~282`);
});

test("tables: code cells never break mid-word", () => {
  assert.match(/table\.t td\.mono, table\.t td\.nw\s*\{([^}]*)\}/.exec(css)?.[1] ?? "", /white-space:\s*nowrap/);
});

test("390: Receipts hides the code column, keeps the time on one line, and the table fits without a min-width", () => {
  assert.match(rule("table.t .codecol"), /display:\s*none/);
  assert.equal(rule("table.t"), "");
  assert.equal(rule("table.t td.whycell"), "");
  assert.match(/table\.t td\.mono, table\.t td\.nw\s*\{([^}]*)\}/.exec(css)?.[1] ?? "", /white-space:\s*nowrap/);
  const src = readFileSync(new URL("../js/views_board.mjs", import.meta.url), "utf8");
  assert.match(src, /h\("td", \{ class: "nw" \}, fmtTime\(x\.rec\.t\)\)/);
  assert.match(src, /h\("td", \{ class: "mono codecol" \}, x\.rec\.code/);
  assert.match(src, /h\("th", \{ class: c === "Code" \? "codecol" : null \}, c\)/);
  assert.match(src, /h\("td", \{ class: "whycell" \}, x\.rec\.why/);
});
