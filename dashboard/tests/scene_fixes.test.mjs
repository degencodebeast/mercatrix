// 12f S1 (timeline right-edge labels never overlap) and S2 (rule diff highlights both clauses).
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, walk } from "./helpers.mjs";

installFakeDom();
const { timelineSvg } = await import("../js/charts.mjs");
const { renderDiff } = await import("../js/views_panels.mjs");

const FONT = 11; // style.css: svg text is 11px; the viewBox is 1000 wide and the svg fills >= 1000 px at 1440x900
const LABEL_X = 808; // R + 8 in charts.mjs

function rightLabels(svg) {
  const out = [];
  walk(svg, (n) => {
    if (n.tag === "text" && Number(n.attrs.x) === LABEL_X) out.push({ y: Number(n.attrs.y), text: n.children.map((c) => c.text ?? "").join("") });
  });
  return out.sort((a, b) => a.y - b.y);
}

function assertNoOverlap(labels) {
  for (let i = 1; i < labels.length; i++) {
    const a = labels[i - 1], b = labels[i];
    assert.ok(a.y + 3 <= b.y - FONT, `labels overlap: "${a.text}" (y ${a.y}) and "${b.text}" (y ${b.y})`);
  }
}

const pt = (i, o = {}) => ({ seq: i, t: `2026-12-05T14:0${i}:00Z`, kind: "quote", f: 44, u: 1, ...o });

test("S1: our bid 6c and venue best ask: none do not overlap", () => {
  const svg = timelineSvg([pt(1, { b: 6 }), pt(2, { b: 6 })], { venueBid: undefined, venueAsk: undefined }, null);
  const labels = rightLabels(svg);
  assert.equal(labels.length, 2); // the fair tag, venue best ask (our bid is a chip on its line now)
  assertNoOverlap(labels);
});

test("S1: bid, ask, venue bid and venue ask all at nearly the same price stay apart", () => {
  const svg = timelineSvg([pt(1, { b: 6, a: 7 }), pt(2, { b: 6, a: 7 })], { venueBid: 6, venueAsk: 7 }, null);
  const labels = rightLabels(svg);
  assert.equal(labels.length, 2); // the fair tag, venue best ask (our bid and ask, and the venue best bid, are chips and rings now)
  assertNoOverlap(labels);
});

const VENUE = "Select the completed round at or before December 16, 2026 at 18:00:00 UTC and a positive answer.";
const REF = "Resolves Yes if any Binance 1 minute candle during the month has a high of 60000.";
const CLAUSE = "any Binance 1 minute candle during the month";

function marks(node) {
  const out = [];
  walk(node, (n) => { if (n.tag === "mark") out.push(n.children.map((c) => c.text ?? "").join("")); });
  return out;
}

test("S2: the rule diff highlights the venue clause and the reference clause", () => {
  const el = renderDiff({ venueText: VENUE, refText: REF, clause: CLAUSE, clauseKind: "verbatim", match: "ADJUSTABLE" });
  const pres = [];
  walk(el, (n) => { if (n.tag === "pre") pres.push(n); });
  assert.equal(pres.length, 2);
  assert.deepEqual(marks(pres[0]), ["at or before December 16, 2026 at 18:00:00 UTC"]);
  assert.deepEqual(marks(pres[1]), [CLAUSE]);
});

test("S2: no recorded clause means no highlight on either side", () => {
  const el = renderDiff({ venueText: VENUE, refText: REF, clause: undefined, match: "SAME" });
  assert.deepEqual(marks(el), []);
});
