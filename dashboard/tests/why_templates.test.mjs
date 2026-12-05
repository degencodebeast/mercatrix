// Ticket 25 item 6: plain why templates, built by code from the record fields (and the previous record of the same market).
// Never an invented number: every figure in the sentence is a field of the record or of the previous record.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");

const prev = { k: "quote", m: "m1", f: 30, u: 2, b: 25, a: 31, t: "2026-12-05T14:00:00Z" };

test("25-6: a reprice says how the fair price moved and what we did to the bid", () => {
  const s = M.whySentence({ k: "reprice", m: "m1", f: 33, u: 2, b: 28, a: 31, rph: "place" }, "HBAR", prev);
  assert.match(s, /^The fair price rose from 30c to 33c, so we raised our bid from 25c to 28c\./);
});

test("25-6: lower price, both sides moved", () => {
  const p = { ...prev, f: 33, b: 28, a: 34 };
  const s = M.whySentence({ k: "reprice", m: "m1", f: 30, u: 2, b: 25, a: 31, rph: "place" }, "HBAR", p);
  assert.match(s, /^The fair price fell from 33c to 30c, so we lowered our bid from 28c to 25c and our ask from 34c to 31c\./);
});

test("25-6: a side with no order says so, with the plain reason code of the record", () => {
  const s = M.whySentence({ k: "reprice", m: "m1", f: 33, u: 2, b: 28, rph: "place", code: "would_cross" }, "HBAR", prev);
  assert.match(s, /We did not place the ask\. Our price would cross an order that already rests on the venue/);
});

test("25-6: no previous record, or nothing moved: the earlier plain sentence", () => {
  assert.match(M.whySentence({ k: "reprice", m: "m1", f: 33, u: 2, b: 28, a: 34, rph: "place" }, "HBAR", null), /^We moved our quote on “HBAR”: bid 28c, ask 34c/);
  assert.match(M.whySentence({ k: "reprice", m: "m1", f: 30, u: 2, b: 25, a: 31, rph: "place" }, "HBAR", prev), /^We moved our quote on/);
});

test("25-6: a previous record without a fair price gives no fair clause, only the order change", () => {
  const s = M.whySentence({ k: "reprice", m: "m1", f: 33, u: 2, b: 28, a: 31, rph: "place" }, "HBAR", { k: "hold", m: "m1", code: "x", b: 25 });
  assert.match(s, /^We raised our bid from 25c to 28c\./);
  assert.doesNotMatch(s, /fair price (rose|fell)/);
});

test("25-6: every number in the sentence comes from the records, none is invented", () => {
  const rec = { k: "reprice", m: "m1", f: 33.5, u: 2, b: 28, a: 31, rph: "place" };
  const s = M.whySentence(rec, "HBAR", { ...prev, f: 30.2, b: 25.5 });
  const nums = [...s.matchAll(/\d+(?:\.\d+)?/g)].map((x) => Number(x[0]));
  const allowed = new Set([33.5, 2, 28, 31, 30.2, 25.5, 25, 30, 33]);
  for (const n of nums) assert.ok(allowed.has(n), `${n} in: ${s}`);
});

test("25-6: previousDecision finds the newest earlier decision of the same market", () => {
  const ds = [{ seq: 2, rec: { k: "quote", m: "a" } }, { seq: 3, rec: { k: "quote", m: "b" } }, { seq: 4, rec: { k: "hold", m: "a" } }, { seq: 6, rec: { k: "reprice", m: "a" } }];
  assert.equal(M.previousDecision(ds, 6, "a").seq, 4);
  assert.equal(M.previousDecision(ds, 2, "a"), null);
  assert.equal(M.previousDecision(ds, 6, "zz"), null);
});

test("25-6: the 'before' of a reprice is the newest earlier record that carried prices, skipping a cancel step", () => {
  const ds = [{ seq: 2, rec: { k: "quote", m: "a", f: 7.5, b: 5.5, a: 9.5 } }, { seq: 3, rec: { k: "reprice", m: "a", rph: "cancel", why: "cancelled bid 5.5c" } }, { seq: 4, rec: { k: "reprice", m: "a", f: 8, b: 6, a: 10 } }];
  assert.equal(M.previousDecision(ds, 4, "a", M.hasPrices).seq, 2);
  assert.equal(M.previousDecision(ds, 4, "a").seq, 3);
});
