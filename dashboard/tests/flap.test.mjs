// R1: the flap turn. 120 ms per tile (from the token), top half then bottom half, never a colour change.
// Under prefers-reduced-motion the new value shows at once. R2: the counter turns when a new record lands.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, walk, textOf } from "./helpers.mjs";

installFakeDom();
const { FLAP_TURN_MS } = await import("../js/tokens.mjs");
const dom = await import("../js/dom.mjs");
const { planFlap, flap, resetFlapMemory, setFlapScheduler } = dom;
const CSS = readFileSync(new URL("../style.css", import.meta.url), "utf8");

const tiles = (el) => { const out = []; walk(el, (n) => { if (n.className?.includes("tile")) out.push(n); }); return out; };
const shown = (el) => tiles(el).map((t) => textOf(t)).join("").replace(/ /g, " ");
const hasTurn = (el) => tiles(el).some((t) => /\bturn\b/.test(t.className));

test("the turn duration is the token: 120 ms, in JS and in the stylesheet", () => {
  assert.equal(FLAP_TURN_MS, 120);
  assert.match(CSS, /--flap-turn:\s*120ms/);
  assert.match(CSS, /animation:\s*flap-turn\s+var\(--flap-turn\)/);
});

test("the keyframes move the tile only: top half then bottom half, no colour property", () => {
  const block = /@keyframes flap-turn\s*{([\s\S]*?)}\s*}/.exec(CSS);
  assert.ok(block, "flap-turn keyframes exist");
  assert.match(block[1], /scaleY\(0\)/);
  assert.doesNotMatch(block[1], /color|background|border|opacity|filter|fill|stroke/i);
});

test("planFlap: only the changed tiles turn; same word = no plan", () => {
  const p = planFlap("HOLD", "QUOTE", { reduced: false });
  assert.equal(p.animate, true);
  assert.equal(p.ms, 120);
  assert.deepEqual(planFlap("HOLD", "HOLD", { reduced: false }), { animate: false, ms: 120, changed: [] });
  assert.deepEqual(planFlap("217", "218", { reduced: false }).changed.map((c) => c.i), [2]);
  assert.deepEqual(planFlap("217", "218", { reduced: false }).changed[0], { i: 2, from: "7", to: "8" });
});

test("planFlap: reduced motion never animates but still lists the change", () => {
  const p = planFlap("217", "218", { reduced: true });
  assert.equal(p.animate, false);
  assert.equal(p.changed.length, 1);
});

test("a changed keyed flap starts on the old character, turns, and shows the new one after the half turn", () => {
  resetFlapMemory();
  globalThis.matchMedia = () => ({ matches: false });
  const jobs = [];
  setFlapScheduler((fn, ms) => jobs.push({ fn, ms }));
  flap("217", { key: "counter" });
  const el = flap("218", { key: "counter" });
  assert.equal(shown(el), "217", "the changed tile begins on the old digit");
  assert.equal(hasTurn(el), true);
  assert.ok(jobs.some((j) => j.ms === FLAP_TURN_MS / 2), "the new digit lands at the half turn");
  assert.ok(jobs.some((j) => j.ms === FLAP_TURN_MS), "the turn class is removed at the end");
  for (const j of jobs.filter((x) => x.ms === FLAP_TURN_MS / 2)) j.fn();
  assert.equal(shown(el), "218");
  for (const j of jobs.filter((x) => x.ms === FLAP_TURN_MS)) j.fn();
  assert.equal(hasTurn(el), false);
});

test("reduced motion: the new value at once, no turn class, nothing scheduled", () => {
  resetFlapMemory();
  globalThis.matchMedia = (q) => ({ matches: /reduce/.test(q) });
  const jobs = [];
  setFlapScheduler((fn, ms) => jobs.push({ fn, ms }));
  flap("217", { key: "counter" });
  const el = flap("218", { key: "counter" });
  assert.equal(shown(el), "218");
  assert.equal(hasTurn(el), false);
  assert.equal(jobs.length, 0);
});

test("during the turn no colour attribute or class changes: only the turn class is added", () => {
  resetFlapMemory();
  globalThis.matchMedia = () => ({ matches: false });
  setFlapScheduler(() => {});
  flap("HOLD", { key: "k", accent: false });
  const el = flap("REFUSE", { key: "k", accent: false });
  for (const t of tiles(el)) assert.doesNotMatch(t.className, /acc|neutral/, "the colour classes live on the flap, not on a tile");
  assert.equal(Object.keys(el.attrs).includes("style"), false);
});

test("first sight of a key, or an unchanged value, does not turn", () => {
  resetFlapMemory();
  globalThis.matchMedia = () => ({ matches: false });
  setFlapScheduler(() => {});
  assert.equal(hasTurn(flap("ACTIVE", { key: "state" })), false);
  assert.equal(hasTurn(flap("ACTIVE", { key: "state" })), false);
  assert.equal(hasTurn(flap("HALTED", { key: "state" })), true);
});

test("reduced-motion media query turns the animation off in the stylesheet", () => {
  assert.match(CSS, /@media \(prefers-reduced-motion: reduce\)\s*{[^}]*\.tile\.turn\s*{\s*animation:\s*none/s);
});

import { counterFlap } from "../js/dom.mjs";
test("R2: the counter flap turns the changed digit when the count goes from N to N+1", () => {
  resetFlapMemory();
  globalThis.matchMedia = () => ({ matches: false });
  setFlapScheduler(() => {});
  assert.equal(hasTurn(counterFlap(216)), false);
  const el = counterFlap(217);
  assert.equal(hasTurn(el), true);
  assert.equal(el.attrs["aria-label"], "217");
  assert.equal(counterFlap(null).attrs["aria-label"], "unavailable");
});
