// DOM writes are text-only: venue text and LLM output must never be parsed as HTML.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { installFakeDom } from "./helpers.mjs";

const { FText } = installFakeDom();
const { h, s, flap, link } = await import("../js/dom.mjs");
const HOSTILE = `<img src=x onerror="alert(1)"><script>boom()</script>`;

test("h(): a hostile string becomes one text node, never parsed (an HTML write would throw)", () => {
  const el = h("p", { class: "x" }, HOSTILE);
  assert.equal(el.children.length, 1);
  assert.ok(el.children[0] instanceof FText);
  assert.equal(el.children[0].text, HOSTILE);
});

test("s(), flap(), link(): same rule; link sets rel noopener for external URLs", () => {
  assert.equal(s("text", {}, HOSTILE).children[0].text, HOSTILE);
  assert.equal(flap("<b>").attrs["aria-label"], "<b>");
  const a = link("https://x.example", HOSTILE);
  assert.equal(a.attrs.rel, "noopener");
  assert.equal(a.children[0].text, HOSTILE);
});

test("source rule: no dashboard module writes HTML (innerHTML, outerHTML, insertAdjacentHTML, document.write)", () => {
  const dir = new URL("../js/", import.meta.url);
  for (const f of readdirSync(dir)) {
    const src = readFileSync(new URL(f, dir), "utf8");
    assert.doesNotMatch(src, /innerHTML|outerHTML|insertAdjacentHTML|document\.write/, f);
  }
});
