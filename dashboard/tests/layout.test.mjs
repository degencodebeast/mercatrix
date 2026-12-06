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

test("390: the timeline fits the width: the narrow drawing shows, the wide one is hidden (no sideways scroll)", () => {
  assert.match(rule(".tl .tl-wide"), /display:\s*none/);
  assert.match(rule(".tl .tl-narrow"), /display:\s*block/);
  assert.match(rule(".tl .tl-narrow"), /width:\s*100%/);
  assert.match(rule(".tl .scroll"), /overflow-x:\s*visible/);
  assert.match(rule(".scroll > svg.tl-wide"), /min-width:\s*1000px/);
});


test("390: ladder text is enlarged so the drawing, scaled to fit, stays readable and uncut", () => {
  assert.match(rule(".ladder svg text"), /font-size:\s*14px/);
  assert.equal(rule(".ladder svg"), "");
});

test("ladder: labels at both price edges stay inside the viewBox", async () => {
  const { installFakeDom, walk } = await import("./helpers.mjs");
  installFakeDom();
  const { ladderSvg } = await import("../js/charts.mjs");
  const svg = ladderSvg({ fair: 1.1, u: 7.5, ourBid: 99, foreign: [{ price: 100, usd: 1, seed: true }], title: "t", market: "m" });
  const [, , w, hgt] = svg.attrs.viewBox.split(" ").map(Number);
  walk(svg, (n) => {
    if (n.tag !== "text" || !/ld-l/.test(n.attrs.class ?? "")) return;
    const text = n.children.map((c) => c.text).join("");
    assert.ok(Number(n.attrs.x) >= 0 && Number(n.attrs.x) + text.length * 8.2 <= w + 0.01, `${text} inside width`);
    assert.ok(Number(n.attrs.y) <= hgt, `${text} inside height`);
  });
});

test("tables: code cells never break mid-word", () => {
  assert.match(/table\.t td\.mono, table\.t td\.nw\s*\{([^}]*)\}/.exec(css)?.[1] ?? "", /white-space:\s*nowrap/);
});

test("390: Receipts hides the code column, keeps the time on one line, and the table fits without a min-width", () => {
  assert.match(rule("table.t .codecol"), /display:\s*none/);
  assert.equal(rule("table.t"), "");
  assert.ok(!/width/.test(rule("table.t td.whycell")), "no width rule on the Why cell here (it only breaks long words)");
  assert.match(/table\.t td\.mono, table\.t td\.nw\s*\{([^}]*)\}/.exec(css)?.[1] ?? "", /white-space:\s*nowrap/);
  const src = readFileSync(new URL("../js/views_board.mjs", import.meta.url), "utf8");
  assert.match(src, /h\("td", \{ class: "nw" \}, fmtTime\(x\.rec\.t\)\)/);
  assert.match(src, /h\("td", \{ class: "mono codecol" \}, x\.rec\.code/);
  assert.match(src, /h\("th", \{ class: c === "Code" \? "codecol" : null \}, c\)/);
  assert.match(src, /whyCell\(ctx, x\)/);
});

test("390: nothing runs off the right edge: steps in 2 columns, long words break inside their box, keys and rows wrap", () => {
  const pipe = /(?:^|\n)@media \(max-width: 639px\) \{ \.pipe \{ grid-template-columns: repeat\(2, minmax\(0, 1fr\)\); \}/.test(css);
  assert.ok(pipe, "the steps grid is 2 columns at narrow width");
  assert.match(rule(".wrap, .sec, .strip, .receipt, .rc-head, .rc-why, .rc-code, .rc-sec, .rc-cols, .ai-read, .why, .hdr, .box"), /overflow-wrap:\s*anywhere/);
  assert.match(rule(".wrap, .sec, .strip, .receipt, .rc-head, .rc-why, .rc-code, .rc-sec, .rc-cols, .ai-read, .why, .hdr, .box"), /min-width:\s*0/);
  assert.match(rule(".key, .try-row, .filters, .hdr-row, .hdr-row .line"), /flex-wrap:\s*wrap/);
  assert.match(rule(".ask-input"), /min-width:\s*0/);
});

test("390: the steps grid really is 2 columns: the last narrow rule wins over the auto-fit rule", () => {
  const rules = [...css.matchAll(/(?:^|\n)(@media \(max-width: 639px\) \{ )?\.pipe \{ grid-template-columns: ([^;]*);/g)].map((m) => [Boolean(m[1]), m[2]]);
  const last = rules[rules.length - 1];
  assert.deepEqual(last, [true, "repeat(2, minmax(0, 1fr))"], JSON.stringify(rules));
});

test("390: feed and Receipts cells break only at spaces and keep their short columns whole (the table scrolls in its own box)", () => {
  const block = [...css.matchAll(/@media \(max-width: 639px\) \{\n  \.scroll table\.t th, \.scroll table\.t td \{([^}]*)\}\n  \.scroll table\.t td:not\(\.whycell\) \{([^}]*)\}\n  \.scroll table\.t td\.whycell \{([^}]*)\}/g)][0];
  assert.ok(block, "the narrow table rules exist");
  assert.match(block[1], /overflow-wrap:\s*normal/);
  assert.match(block[1], /word-break:\s*normal/);
  assert.match(block[2], /white-space:\s*nowrap/);
  assert.match(block[3], /overflow-wrap:\s*anywhere/);
});
