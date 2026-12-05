// Ticket 25: dashboard fixes from the gap check.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const D = await import("../js/dom.mjs");

const emptyRoot = () => ({ querySelectorAll: () => [] });

test("25-1: a poll redraw of the same view keeps the scroll position; a view change does not", async () => {
  const calls = [];
  globalThis.window = { scrollY: 480, scrollTo: (x, y) => calls.push([x, y]) };
  // the redraw empties the page, so the browser resets the scroll to the top
  await D.redrawKeeping(emptyRoot(), async () => { window.scrollY = 0; }, true);
  assert.deepEqual(calls, [[0, 480]]);
  calls.length = 0;
  window.scrollY = 480;
  await D.redrawKeeping(emptyRoot(), async () => { window.scrollY = 0; }, false);
  assert.deepEqual(calls, []);
  delete globalThis.window;
});
