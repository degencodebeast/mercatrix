// Step 6 "Order" of the receipt pipeline must follow the record kind and never contradict the "Our order" line.
import test from "node:test";
import assert from "node:assert/strict";
import { pipelineFor, orderAction } from "../js/model.mjs";

// One record per decision shape the agent writes (same shapes the verify run seeds).
const RECS = {
  quote: { k: "quote", code: "quote", f: 7.5, u: 1.5, d: 2, b: 5.5, a: 9.5, s: 1, mc: "ADJUSTABLE" },
  repriceCancel: { k: "reprice", code: "reprice_cancel", rid: "r1", rph: "cancel", f: 8, u: 1.5, why: "cancelled bid 5.5c, ask 9.5c; fair moved" },
  repriceCancelBid: { k: "reprice", rid: "r1", rph: "cancel", f: 8, u: 1.5, why: "cancelled bid 5.5c; fair moved" },
  repricePlace: { k: "reprice", code: "reprice_place", rid: "r1", rph: "place", f: 8, u: 1.5, d: 2, b: 6, a: 10, s: 1 },
  take: { k: "take", f: 30, u: 3, tk: { id: "o1", age: 9, ff: 30, p: 25 }, mc: "SAME" },
  hold: { k: "hold", code: "would_cross", f: 8, u: 1.5, mc: "SAME", why: "ask 10.0c would cross a resting bid" },
  vetoHold: { k: "hold", code: "veto_hold", rv: { v: "hold", c: "x" }, f: 8, u: 1.5 },
  refuse: { k: "refuse", code: "different", mc: "DIFFERENT" },
  refuseCancel: { k: "refuse", code: "different", mc: "DIFFERENT", rid: "r2", rph: "cancel", why: "cancelled bid 28c; reference rules settle on a different event" },
  pull: { k: "pull", code: "pull", why: "deribit price older than 120 s" },
  pullCancel: { k: "pull", code: "pull", rph: "cancel", why: "cancelled ask 9.5c; trading halted" },
};
const step6 = (rec) => pipelineFor(rec, 5)[5].result;

test("step 6: a reprice cancel record says cancel, off-chain and never signed order", () => {
  const r = step6(RECS.repriceCancel);
  assert.match(r, /^cancel .*off-chain$/);
  assert.match(r, /bid/);
  assert.match(r, /ask/);
  assert.doesNotMatch(r, /signed order/);
  assert.equal(step6(RECS.repriceCancelBid), "cancel bid, off-chain");
});

test("step 6: a placement keeps signed order, off-chain", () => {
  assert.equal(step6(RECS.repricePlace), "signed order, off-chain");
  assert.equal(step6(RECS.quote), "signed order, off-chain");
  assert.equal(step6(RECS.take), "signed order, off-chain");
});

test("step 6: hold and refuse and pull without cancel claim no order", () => {
  for (const k of ["hold", "vetoHold", "refuse", "pull"]) {
    const r = step6(RECS[k]);
    assert.equal(r, "no order", k);
  }
});

test("step 6: a cancel inside a refuse or pull still reads as a cancel", () => {
  assert.equal(step6(RECS.refuseCancel), "cancel bid, off-chain");
  assert.equal(step6(RECS.pullCancel), "cancel ask, off-chain");
});

test("step 6 and the Our order line never contradict, for every record kind", () => {
  for (const [name, rec] of Object.entries(RECS)) {
    const act = orderAction(rec);
    const claimsOrder = /signed order|on-chain/.test(step6(rec));
    assert.equal(claimsOrder, act.kind === "place", `${name}: step 6 claims an order only for a placement`);
    if (act.kind === "place") assert.notEqual(act.line, "no order", `${name}: Our order must show the order`);
    else assert.ok(!/^bid |^ask /.test(act.line), `${name}: Our order shows no live price`);
    if (act.kind === "cancel") assert.match(step6(rec), /^cancel /, name);
  }
});

test("whySentence: a reprice cancel record does not say 'moved ... no order'", async () => {
  const { whySentence } = await import("../js/model.mjs");
  const s = whySentence(RECS.repriceCancel, "HBAR");
  assert.match(s, /cancelled our quote on \u201cHBAR\u201d/);
  assert.doesNotMatch(s, /no order/);
});
