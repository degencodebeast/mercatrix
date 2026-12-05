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

// 25-3: the verdict line and the diff line come from two Python fields (the Decision's match; the first rejected
// reference's match). When they differ, the diff line must say it is about the rejected reference, not "Match class".
const { renderAnswer } = await import("../js/views_panels.mjs");
const { textOf } = await import("./helpers.mjs");
const answer = (match, diffMatch, would) => ({
  match, would, fair: 0.4, u: 0.02, reasons: ["r"], cached: false, label: "PAPER",
  diff: diffMatch ? { venue_text: "v", ref_text: "r", clause: null, clause_kind: null, match: diffMatch } : null,
});
const paras = (el) => { const out = []; walk(el, (n) => { if (n.tag === "p") out.push(textOf(n)); }); return out; };

test("25-3: the verdict and the diff line never both claim a different Match class", () => {
  const cases = [["SAME", "SAME"], ["ADJUSTABLE", "ADJUSTABLE"], ["DIFFERENT", "DIFFERENT"], ["ADJUSTABLE", "DIFFERENT"], ["SAME", "DIFFERENT"]];
  for (const [m, dm] of cases) {
    const lines = paras(renderAnswer(answer(m, dm, m === "DIFFERENT" ? "refuse" : "quote"), [], false));
    const claims = lines.flatMap((l) => [...l.matchAll(/(?<!Rejected reference, )[Mm]atch class:? (SAME|ADJUSTABLE|DIFFERENT)/g)].map((x) => x[1]));
    assert.equal(new Set(claims).size, 1, `${m}/${dm}: ${claims.join(",")}`);
    assert.equal(claims[0], m);
  }
  const mixed = paras(renderAnswer(answer("ADJUSTABLE", "DIFFERENT", "quote"), [], false)).join(" | ");
  assert.match(mixed, /Rejected reference \(DIFFERENT\)/); // no name in the response: the plain fallback
  const named = answer("ADJUSTABLE", "DIFFERENT", "quote");
  named.diff.ref_venue = "polymarket";
  named.diff.ref_title = "Will Bitcoin dip to $60,000 in December?";
  assert.match(paras(renderAnswer(named, [], false)).join(" | "), /Rejected reference: Polymarket Will Bitcoin dip to \$60,000 in December\? \(DIFFERENT\)/);
});

test("25-3: an unread answer (no match) shows no Match class at all", () => {
  const lines = paras(renderAnswer({ match: null, would: "refuse", fair: null, reasons: ["no_llm_key"], cached: false, label: "PAPER", diff: null }, [], false));
  assert.ok(lines.every((l) => !/Match class (SAME|ADJUSTABLE|DIFFERENT)/.test(l)));
});

// 25: at 390 px the timeline scrolls inside its box; after a draw it shows the NOW edge (the right end).
test("25: after a draw the timeline boxes are scrolled to their right end", () => {
  const boxes = [{ scrollWidth: 1000, scrollLeft: 0 }, { scrollWidth: 640, scrollLeft: 0 }];
  D.scrollToNow({ querySelectorAll: (sel) => (sel === ".tl .scroll" ? boxes : []) });
  assert.deepEqual(boxes.map((b) => b.scrollLeft), [1000, 640]);
});
