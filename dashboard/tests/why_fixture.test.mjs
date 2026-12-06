// Ticket 27: the same record fixture as tests/test_whytext.py. Both sides must give the same sentence.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const cases = JSON.parse(readFileSync(new URL("../../tests/fixtures/why_cases.json", import.meta.url), "utf8"));

for (const c of cases) {
  test(`27: shared why fixture: ${c.name}`, () => {
    assert.equal(M.whySentence(c.rec, c.title, c.prev), c.sentence);
  });
}
