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
