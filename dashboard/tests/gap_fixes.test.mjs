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

// 25-2: the More list is an absolutely placed box. Inside the nav, whose overflow-x:auto clips it, it showed empty.
const { renderHeader, MORE } = await import("../js/header.mjs");
const { splitRun, staleness } = await import("../js/model.mjs");
const { walk } = await import("./helpers.mjs");
const NOW = Date.parse("2026-12-05T14:00:20Z");
const status = { trading_state: "ACTIVE", cause: null, at: "2026-12-05T14:00:15Z", capital_used_usd: 1, capital_cap_usd: 4, breaker_trips: 0, open_orders: 0, markets: [] };
const hdrCtx = () => ({ cfg: { MODE: "PAPER", API_BASE_URL: "" }, data: { rows: [], status, starting: false, errors: [], count: 0 }, run: splitRun([]), rows: [], stale: staleness(status, NOW) });

test("25-2: More lists a link for each extra view, and sits outside the clipping nav", () => {
  globalThis.matchMedia = () => ({ matches: false });
  const el = renderHeader(hdrCtx(), "board", NOW, NOW);
  let more = null;
  let insideNav = false;
  const find = (n, inNav) => {
    if (n.className === "more") { more = n; insideNav = inNav; }
    for (const c of n.children ?? []) find(c, inNav || n.tag === "nav");
  };
  find(el, false);
  assert.ok(more, "the More menu exists");
  const hrefs = [];
  walk(more, (n) => { if (n.tag === "a") hrefs.push(n.attrs.href); });
  assert.deepEqual(hrefs, MORE.map((m) => m.href));
  assert.ok(MORE.length >= 3);
  assert.equal(insideNav, false, "More must not sit in the overflow-clipped nav");
});
