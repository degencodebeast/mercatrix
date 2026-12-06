// The footer "Tour" button: on the board only; a click starts the tour; the banner and the button start it the same way.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, walk, textOf } from "./helpers.mjs";

installFakeDom();
const { renderFooter } = await import("../js/footer.mjs");
const src = (f) => readFileSync(new URL(`../js/${f}`, import.meta.url), "utf8");
const buttons = (el) => { const out = []; walk(el, (n) => { if (n.tag === "button") out.push(n); }); return out; };

test("with no onTour, the footer has no Tour button", () => {
  assert.equal(buttons(renderFooter({ cfg: { MODE: "LIVE" }, run: null })).length, 0);
});
test("with onTour, the footer has one Tour button and a click calls it", () => {
  let n = 0;
  const b = buttons(renderFooter({ cfg: { MODE: "LIVE" }, run: null, onTour: () => { n += 1; } }));
  assert.equal(b.length, 1);
  assert.equal(textOf(b[0]), "Tour");
  b[0].listeners.click();
  assert.equal(n, 1);
});
test("the app gives the footer the tour on the board view only; the banner uses the same start", () => {
  assert.match(src("app.mjs"), /onTour: view === "board" \? \(\) => startTour\(/);
  assert.match(src("views_board.mjs"), /onTake: \(\) => startTour\(/);
  assert.match(src("tour.mjs"), /export const startTour/);
});
