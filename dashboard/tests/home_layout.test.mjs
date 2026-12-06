// Home page layout (design): "How it decides" is ONE row of seven cells at desktop widths; the judge path is three numbered cards in a row.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
const home = readFileSync(new URL("../js/home.mjs", import.meta.url), "utf8");
const M = await import("../js/model.mjs");
const rule = (sel) => { const out = []; for (const m of css.matchAll(new RegExp(`${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`, "g"))) out.push(m[1]); return out.join(" "); };
// the rules inside the media query that starts with `q` (the first block that has the selector)
const inMedia = (q, sel) => { const m = new RegExp(`@media \\(${q}\\)\\s*\\{[^\\n}]*?${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(css); return m ? m[1] : ""; };

test("the pipeline has seven steps and the home draws one cell for each", () => {
  assert.equal(M.PIPELINE.length, 7);
  assert.match(home, /pipe\.map\(\(c, i\) => h\("div", \{ class: c\.status \}/);
});

test("How it decides: a seven-column grid at desktop widths, so all seven cells sit in one row", () => {
  assert.match(rule(".home .pipe-mini"), /display:\s*grid/);
  assert.match(rule(".home .pipe-mini"), /grid-template-columns:\s*repeat\(7,\s*minmax\(0,\s*1fr\)\)/);
  assert.ok(!/flex-wrap/.test(rule(".home .pipe-mini")), "no flex wrap at desktop widths");
});

test("How it decides runs the full width, under the judge path (the two columns are gone)", () => {
  assert.match(rule(".home .grid"), /grid-template-columns:\s*minmax\(0,\s*1fr\)/);
});

test("it wraps only at narrow widths: four columns on a tablet, two on a phone", () => {
  assert.match(inMedia("max-width: 1100px", ".home .pipe-mini"), /repeat\(4,/);
  assert.match(inMedia("max-width: 639px", ".home .pipe-mini"), /repeat\(2,/);
});

test("a cell never forces the page wider: it may shrink and wraps its words", () => {
  assert.match(rule(".home .pipe-mini div"), /min-width:\s*0/);
  assert.match(rule(".home .pipe-mini div"), /overflow-wrap:\s*(anywhere|break-word)/);
});
