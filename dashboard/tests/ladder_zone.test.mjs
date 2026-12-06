// Ruling A: the ladder shades prices outside the venue's band (below 5c, above 95c) and says why in its legend. One dashboard constant,
// held equal to the agent's own band by reading src/mercatrix/strategy.py.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

test("the dashboard's price band equals the agent's (strategy.py BAND_LO and BAND_HI)", () => {
  const src = readFileSync(new URL("../../src/mercatrix/strategy.py", import.meta.url), "utf8");
  const lo = /^BAND_LO = Prob\(([0-9.]+)\)/m.exec(src), hi = /^BAND_HI = Prob\(([0-9.]+)\)/m.exec(src);
  assert.ok(lo && hi, "the agent's band constants were not found in src/mercatrix/strategy.py");
  assert.deepEqual(M.TICK_BAND, [Math.round(Number(lo[1]) * 100), Math.round(Number(hi[1]) * 100)]);
});

test("the band constant is shared by the ladder and the receipt's safety rows (model.mjs); the Policy, verify, header and home views do not use it", async () => {
  for (const f of ["views_panels.mjs", "views_verify.mjs", "header.mjs", "home.mjs", "footer.mjs"]) assert.ok(!/TICK_BAND|5c to 95c/.test(readFileSync(new URL(`../js/${f}`, import.meta.url), "utf8")), f);
  const vb = readFileSync(new URL("../js/views_board.mjs", import.meta.url), "utf8");
  assert.ok(!/TICK_BAND/.test(vb), "the receipt reads it through model.mjs safetyRows, not by itself");
  assert.ok(/TICK_BAND/.test(readFileSync(new URL("../js/charts.mjs", import.meta.url), "utf8")));
  assert.ok(/TICK_BAND\[0\]/.test(readFileSync(new URL("../js/model.mjs", import.meta.url), "utf8")));
  // the Policy view lists no row for the band (it is the venue's rule, not a Policy setting): read from its own row list, not from source text
  const { POLICY_ROWS } = await import("../js/views_panels.mjs");
  assert.ok(POLICY_ROWS.length > 10);
  for (const [key, name, , meaning] of POLICY_ROWS) assert.ok(!/band|5c to 95c|outside_tick/i.test(`${key} ${name} ${meaning}`), `Policy row ${key} names the band`);
});

const row = (fair, over = {}) => ({ market: "mA", title: "T", fair, u: 1, ourBid: null, ourAsk: null, foreign: [], held: [], hasBook: true, venueBid: null, venueAsk: null, ...over });
const zones = (svg) => { const out = []; walk(svg, (n) => { if (n.attrs?.class === "ld-zone") out.push(n); }); return out; };

test("ladderZones: the parts of the axis below the low edge and above the high edge", () => {
  assert.deepEqual(C.ladderZones(2, 12), [[2, 5]]);
  assert.deepEqual(C.ladderZones(90, 99), [[95, 99]]);
  assert.deepEqual(C.ladderZones(0, 100), [[0, 5], [95, 100]]);
  assert.deepEqual(C.ladderZones(10, 80), []);
  assert.deepEqual(C.ladderZones(5, 95), []);
});

test("a ladder whose axis reaches below 5c shades that part and its legend says 'Prism accepts orders only from 5c to 95c'", () => {
  const el = C.ladderView(row(2.6), { auto: true });
  const z = zones(C.ladderSvg(row(2.6), { auto: true }));
  assert.equal(z.length, 1);
  assert.ok(textOf(z[0].children[0]).includes("Prism accepts orders only from 5c to 95c"));
  assert.ok(textOf(el).includes("Prism accepts orders only from 5c to 95c"));
  // the shaded part ends where 5c is: its right edge lies on the 5c tick
  let tick5 = null; walk(C.ladderSvg(row(2.6), { auto: true }), (n) => { if (n.tag === "text" && n.attrs.class === "ld-tl" && textOf(n) === "5c") tick5 = Number(n.attrs.x); });
  if (tick5 !== null) assert.ok(Math.abs(Number(z[0].attrs.x) + Number(z[0].attrs.width) - tick5) < 0.6, "zone ends at 5c");
});

test("no zone and no legend entry when the axis stays inside the band; the 0 to 100 axis shades both ends", () => {
  assert.equal(zones(C.ladderSvg(row(40), { auto: true })).length, 0);
  assert.ok(!textOf(C.ladderView(row(40), { auto: true })).includes("Prism accepts orders"));
  assert.equal(zones(C.ladderSvg(row(40), { auto: false })).length, 2);
});
