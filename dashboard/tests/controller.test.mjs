// F1: a hung fetch must not freeze the board as live. A timer re-checks staleness whatever the polls do.
// The in-flight guard holds while a poll runs and is released in `finally`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createController } from "../js/controller.mjs";
import { staleness, stateReadout } from "../js/model.mjs";
import { loadAll, createCache } from "../js/data.mjs";

const T0 = Date.parse("2026-12-05T14:00:00Z");
const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, "Z");
const json = (body) => ({ ok: true, status: 200, json: async () => body });
const CFG = { MODE: "PAPER", API_BASE_URL: "http://api.test", HCS_TOPIC_ID: "", MIRROR_BASE_URL: "https://m.example" };
const status = (at) => ({ trading_state: "ACTIVE", cause: null, at, markets: [], policy_hash: "h", mode: "PAPER" });

function rig() {
  let now = T0;
  let hang = false;
  const calls = [];
  const fetchFn = async (url) => {
    calls.push(url);
    if (hang && url.endsWith("/status")) return new Promise(() => {}); // never answers, ignores any abort signal
    return url.endsWith("/records") ? json([]) : json(status(iso(T0)));
  };
  const renders = [];
  const ctl = createController({ cfg: CFG, fetchFn, now: () => now, render: (data, at) => renders.push({ data, at }), timeoutMs: 30 });
  return { ctl, renders, calls, setHang: (v) => (hang = v), advance: (ms) => (now += ms) };
}

test("never-resolving fetch: after 30 s the tick re-renders and the board is stale (UNKNOWN (stale), never ACTIVE)", async () => {
  const r = rig();
  await r.ctl.refresh();
  assert.equal(r.renders.length, 1);
  assert.equal(stateReadout(r.renders[0].data.status, false, r.renders[0].at).word, "ACTIVE");
  r.setHang(true);
  r.advance(5_000);
  const hung = r.ctl.refresh(); // the status request never answers
  r.advance(26_000); // 31 s after the last good status
  r.ctl.tick();
  const last = r.renders.at(-1);
  assert.equal(last.at, T0 + 31_000);
  assert.equal(staleness(last.data.status, last.at).stale, true);
  assert.equal(stateReadout(last.data.status, false, last.at).word, "UNKNOWN (stale)");
  await hung; // the fetch timeout ends it
});

test("tick does not re-render when nothing changed (no flicker) and renders once when 30 s pass", async () => {
  const r = rig();
  await r.ctl.refresh();
  r.advance(10_000);
  r.ctl.tick();
  r.ctl.tick();
  assert.equal(r.renders.length, 1);
  r.advance(25_000);
  r.ctl.tick();
  r.ctl.tick();
  assert.equal(r.renders.length, 2);
});

test("in-flight guard: a second refresh while one runs does no fetch; `finally` releases it after a timeout", async () => {
  const r = rig();
  await r.ctl.refresh();
  r.setHang(true);
  r.calls.length = 0;
  const first = r.ctl.refresh();
  const during = await r.ctl.refresh();
  assert.equal(during, false);
  assert.equal(r.calls.length, 2, "one /records and one /status, nothing from the skipped poll");
  const done = await first;
  assert.equal(done, true);
  assert.ok(r.renders.at(-1).data.errors.some((e) => /timeout/i.test(e)), "the hung status reads as a timeout error");
  r.setHang(false);
  r.calls.length = 0;
  assert.equal(await r.ctl.refresh(), true, "the guard was reset in finally");
  assert.equal(r.calls.length, 2);
});

test("a load that throws still releases the guard and renders an error state", async () => {
  let boom = true;
  const renders = [];
  const ctl = createController({ cfg: CFG, fetchFn: async () => json([]), render: (d) => renders.push(d), load: async () => { if (boom) throw new Error("kaboom"); return { rows: [], status: null, starting: false, errors: [] }; } });
  await ctl.refresh();
  assert.match(renders[0].errors[0], /kaboom/);
  boom = false;
  assert.equal(await ctl.refresh(), true);
});

test("loadAll: a fetch with no answer ends in a timeout error after timeoutMs", async () => {
  const f = async (u) => (u.endsWith("/status") ? new Promise(() => {}) : json([]));
  const d = await loadAll(CFG, f, createCache(), { timeoutMs: 20 });
  assert.match(d.errors.join(" "), /timeout/i);
  assert.equal(d.status, null);
});
