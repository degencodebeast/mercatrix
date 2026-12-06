// A poll redraw must not move a reader: scrolled down or typing, the body waits; near the top it redraws.
import test from "node:test";
import assert from "node:assert/strict";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");

test("near the top and not typing: the page may redraw", () => {
  assert.equal(M.holdRedraw({ scrollY: 0, typing: false }), false);
  assert.equal(M.holdRedraw({ scrollY: M.READING_SCROLL_PX, typing: false }), false);
});
test("scrolled down past the board: the page waits", () => {
  assert.equal(M.holdRedraw({ scrollY: M.READING_SCROLL_PX + 1 }), true);
  assert.equal(M.holdRedraw({ scrollY: 2400 }), true);
});
test("typing in a box: the page waits, even at the top", () => {
  assert.equal(M.holdRedraw({ scrollY: 0, typing: true }), true);
});
test("a held redraw stays pending: the key is not updated by the hold", () => {
  const data = { rows: [{ seq: 1 }], status: {}, starting: false };
  const k1 = M.redrawKey("board", data, false);
  const next = { ...data, rows: [{ seq: 1 }, { seq: 2 }] };
  assert.equal(M.needsRedraw({ drawn: true, view: "board", lastKey: k1, data: next }), true);
});
test("the design's two route names reach the same views", () => {
  assert.equal(M.parseLocation("/market", "").view, "markets");
  assert.equal(M.parseLocation("/judge", "").view, "try");
});
