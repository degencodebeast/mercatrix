// B1: the home page text. The home module draws on import, so its copy is checked in the source.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const home = readFileSync(new URL("../js/home.mjs", import.meta.url), "utf8");
const index = readFileSync(new URL("../index.html", import.meta.url), "utf8");

test("home headline: reads the fine print; the flap row is READS THE FINE PRINT", () => {
  assert.ok(home.includes("The market maker that reads the fine print before it quotes."));
  assert.ok(home.includes('["READS", "THE", "FINE", "PRINT"]'));
  assert.doesNotMatch(home + index, /reads the rules before it quotes|"READS", "THE", "RULES"/);
  assert.ok(index.includes("reads the fine print before it quotes"));
});

test("home example line: the real Prism and Polymarket 60k pair, with the Dec 16 18:00 UTC time", () => {
  assert.ok(home.includes("Prism and Polymarket both list a Bitcoin 60k market for December. Prism's settles on the price at 18:00 UTC on Dec 16. Polymarket's pays if Bitcoin dips to 60k at any minute in December. Mercatrix reads both rules and refuses to copy the price."));
});

test("home has no token pills, its footer keeps the tokens, and it keeps the one-line subline", () => {
  const dom = readFileSync(new URL("../js/dom.mjs", import.meta.url), "utf8");
  assert.ok(!/tokenPills/.test(dom + home), "no token pills on the home");
  assert.ok(dom.includes('TOKENS = "EXPERIMENTAL \\u00b7 NOT_PROVEN_EDGE"') && readFileSync(new URL("../js/footer.mjs", import.meta.url), "utf8").includes("TOKENS"), "the footer line keeps the exact tokens");
  assert.ok(home.includes("renderFooter"), "the home still has its footer");
  assert.ok(home.includes("It prices Prism markets from bigger markets, places or refuses orders on its own, and records every decision"));
  assert.ok(home.includes("record count unavailable"));
});

test("home check step: no repeated ending; a cancel names the HCS record after the on-chain link", () => {
  assert.ok(!home.includes("and its HCS record"), "the repeated ending is gone");
  assert.ok(home.includes('`HCS record #${pick.seq} on HashScan`), pick.rec.tx ? `, and HCS record #${pick.seq}.` : "."'), "HCS record #n on HashScan. / The on-chain cancel on HashScan, and HCS record #n.");
});
