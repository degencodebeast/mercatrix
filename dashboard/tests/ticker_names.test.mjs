// The ticker on the board rows and the market tabs: a known word, the Federal Reserve as FED, never a fragment of the market id.
import test from "node:test";
import assert from "node:assert/strict";
import { ticker } from "../js/views_board.mjs";

test("the Fed market is FED, not an id fragment", () => {
  assert.equal(ticker("Will the Federal Reserve change its target rate in December?", "01a2fed1-0000-0000-0000-000000000000"), "FED");
});
test("known tickers stay", () => {
  assert.equal(ticker("Will HBAR be at or above $0.05?", "x"), "HBAR");
  assert.equal(ticker("Will Bitcoin (BTC) be at or above $60k?", "x"), "BTC");
});
test("an unknown title shows its first name word, not the id", () => {
  const t = ticker("Will Tesla deliver more cars?", "01a2abcd-eeee-0000-0000-00000000ee11");
  assert.equal(t, "TESLA");
  assert.ok(!/EE11/.test(t));
});
