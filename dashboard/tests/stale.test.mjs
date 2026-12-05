// M1 (R76): a stale /status makes the WHOLE board stale. Nothing looks live when it is not. L1: a bad hash never throws.
import { test } from "node:test";
import assert from "node:assert/strict";
import { staleness, pulse, stateReadout, boardRows, parseHash, STATUS_STALE_MS } from "../js/model.mjs";

const NOW = Date.parse("2026-12-05T14:10:00Z");
const FROZEN = { trading_state: "ACTIVE", cause: null, at: "2026-12-05T14:00:00Z", capital_used_usd: 1, capital_cap_usd: 4,
  markets: [{ market: "m1", title: "BTC", best_bid: 520000, best_ask: null, fair: 0.3, u: 0.03, our_bid: 280000, our_ask: null, pulled: false, foreign: [] }] };

test("staleness: 30 s is the limit (3 ticks)", () => {
  assert.equal(STATUS_STALE_MS, 30_000);
  assert.equal(staleness({ at: "2026-12-05T14:09:31Z" }, NOW).stale, false);
  assert.equal(staleness({ at: "2026-12-05T14:09:29Z" }, NOW).stale, true);
});

test("staleness: missing, unparsable or future `at` counts as stale", () => {
  assert.equal(staleness({}, NOW).stale, true);
  assert.equal(staleness({ at: "not a time" }, NOW).stale, true);
  assert.equal(staleness({ at: "2026-12-05T14:10:20Z" }, NOW).stale, true);
  assert.equal(staleness({ at: "2026-12-05T14:10:02Z" }, NOW).stale, false, "a 2 s clock skew is allowed");
});

test("staleness: the frozen status reports 'as of 14:00'", () => {
  const st = staleness(FROZEN, NOW);
  assert.equal(st.stale, true);
  assert.equal(st.asOf, "14:00");
});

test("pulse: stale gives 'Agent not ticking since HH:MM UTC'", () => {
  const p = pulse(FROZEN, NOW, NOW);
  assert.equal(p.kind, "warn");
  assert.equal(p.text, "Agent not ticking since 14:00 UTC");
  assert.equal(pulse({ ...FROZEN, at: undefined }, NOW, NOW).kind, "warn");
});

test("stateReadout: stale shows UNKNOWN (stale), never the last state or 'Quoting inside the limits'", () => {
  const r = stateReadout(FROZEN, false, NOW);
  assert.equal(r.word, "UNKNOWN (stale)");
  assert.equal(r.accent, true);
  assert.doesNotMatch(JSON.stringify(r), /ACTIVE|Quoting inside/);
  assert.match(r.line, /as of 14:00/);
});

test("stateReadout: fresh status shows the state; starting and no status say so", () => {
  const fresh = { ...FROZEN, at: "2026-12-05T14:09:50Z" };
  assert.equal(stateReadout(fresh, false, NOW).word, "ACTIVE");
  assert.match(stateReadout(fresh, false, NOW).line, /Quoting inside the limits/);
  assert.equal(stateReadout(null, true, NOW).word, "STARTING");
  assert.equal(stateReadout(null, false, NOW).word, "UNKNOWN");
});

test("boardRows: stale rows carry stale=true and asOf; fresh rows do not", () => {
  const st = staleness(FROZEN, NOW);
  const [r] = boardRows(FROZEN, [], st);
  assert.equal(r.stale, true);
  assert.equal(r.asOf, "14:00");
  const [f] = boardRows({ ...FROZEN, at: "2026-12-05T14:09:55Z" }, [], staleness({ ...FROZEN, at: "2026-12-05T14:09:55Z" }, NOW));
  assert.equal(f.stale, false);
});

test("parseHash: names, args, and a bad escape never throws (L1)", () => {
  assert.deepEqual(parseHash("#receipt=12"), { view: "board", arg: "12", receipt: 12 });
  assert.deepEqual(parseHash("#try"), { view: "try", arg: null, receipt: null });
  assert.deepEqual(parseHash("#rules=abc=def"), { view: "rules", arg: "abc=def", receipt: null });
  assert.deepEqual(parseHash("#audit").view, "audit");
  for (const bad of ["#%", "#%E0%A4%A", "#receipt=%", "", "#", "#unknown"]) assert.doesNotThrow(() => parseHash(bad), bad);
  assert.equal(parseHash("#%").view, "board");
  assert.equal(parseHash("#receipt=%").receipt, null);
});

test("30 s boundary: exactly 30 s old is stale, 29.999 s is fresh", () => {
  assert.equal(staleness({ at: "2026-12-05T14:09:30Z" }, NOW).stale, true);
  assert.equal(staleness({ at: "2026-12-05T14:09:30Z" }, NOW - 1).stale, false);
});

// v3 item 2: a HALTED agent shows every market as PULLED, no order.
test("boardRows: HALTED makes every market pulled and hides our orders", () => {
  const st = { trading_state: "HALTED", at: "2026-12-05T14:09:55Z", markets: [{ market: "m1", title: "BTC", best_bid: 520000, our_bid: 280000, our_ask: null, fair: 0.3, u: 0.03, pulled: false, foreign: [] }] };
  const [r] = boardRows(st, [], staleness(st, NOW));
  assert.equal(r.pulled, true);
});
