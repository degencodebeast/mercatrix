// 12f (d): L1 the 5 s staleness tick is registered in app.mjs; L2 list views redraw when new records arrive.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();

test("L1: app.mjs registers the 1 s clock, the 10 s poll and the 5 s staleness tick", async () => {
  const timers = [];
  globalThis.setInterval = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  globalThis.window = { MX_CONFIG: { MODE: "PAPER", API_BASE_URL: "" }, addEventListener() {} };
  globalThis.location = { hash: "" };
  globalThis.sessionStorage = { getItem: () => null, setItem() {} };
  globalThis.fetch = () => new Promise(() => {}); // the first poll never answers: nothing renders
  const realTimeout = globalThis.setTimeout;
  globalThis.setTimeout = () => 0; // the 10 s fetch timeout never fires either
  await import("../js/app.mjs");
  await new Promise((r) => setImmediate(r));
  globalThis.setTimeout = realTimeout;
  assert.deepEqual(timers.map((t) => t.ms).sort((a, b) => a - b), [1000, 5000, 10000]);
});

test("L2: list views redraw their body on every poll; try and rules keep their page", async () => {
  const { redrawsOnPoll } = await import("../js/model.mjs");
  for (const v of ["board", "audit", "receipts", "markets", "policy", "proof"]) assert.equal(redrawsOnPoll(v), true, v);
  for (const v of ["try", "rules"]) assert.equal(redrawsOnPoll(v), false, v);
});

test("L2: app.mjs asks redrawsOnPoll, not a view list of its own", () => {
  const src = readFileSync(new URL("../js/app.mjs", import.meta.url), "utf8");
  assert.match(src, /redrawsOnPoll\(view\)/);
});
