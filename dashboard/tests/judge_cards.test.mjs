// Home, the judge path: three numbered cards in a row, in the design's order, links as before.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const { judgeCard, JUDGE_TITLES } = await import("../js/judge_cards.mjs");
const { link } = await import("../js/dom.mjs");
const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
const home = readFileSync(new URL("../js/home.mjs", import.meta.url), "utf8");
const rule = (sel) => { const out = []; for (const m of css.matchAll(new RegExp(`${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`, "g"))) out.push(m[1]); return out.join(" "); };

test("the three titles are the design's, in its order", () => {
  assert.deepEqual(JUDGE_TITLES, ["Watch a live decision", "Check it on Hedera", "Try to trick it"]);
});

test("a card is a number tile, a bold title and the detail; the link keeps its text and address", () => {
  const c = judgeCard(1, link("/board#receipt=7", "Open /board with the latest Reprice selected"));
  assert.equal(c.tag, "li");
  assert.equal(c.attrs["data-step"], "1");
  const kids = (cls) => { const out = []; walk(c, (n) => { if (n.className === cls) out.push(n); }); return out; };
  assert.equal(textOf(kids("jnum")[0]), "1");
  assert.equal(kids("jnum")[0].attrs["aria-hidden"], "true");
  assert.equal(textOf(kids("jtitle")[0]), "Watch a live decision");
  let a = null; walk(c, (n) => { if (n.tag === "a") a = n; });
  assert.equal(a.attrs.href, "/board#receipt=7");
  assert.equal(textOf(a), "Open /board with the latest Reprice selected");
});

test("home.mjs builds the three cards 1, 2, 3 in one ordered list, and keeps its links", () => {
  const order = [...home.matchAll(/judgeCard\((\d)/g)].map((m) => m[1]);
  assert.deepEqual(order.slice(0, 3), ["1", "2", "3"]);
  assert.ok(home.includes("class: \"judge\""), "the list has the judge class");
  assert.ok(home.includes("/board#try") && home.includes("Give it a planted rule text"));
  assert.ok(home.includes("/board#receipt="));
  assert.ok(!/h\("b", \{\}, "Watch a live decision\. "\)/.test(home), "the old run-in titles are gone");
});

test("the cards sit in a row of three at desktop widths and stack on a phone", () => {
  assert.match(rule(".home .judge"), /display:\s*grid/);
  assert.match(rule(".home .judge"), /grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(css, /@media \(max-width: 800px\) \{ \.home \.judge \{ grid-template-columns: minmax\(0, 1fr\); \} \}/);
  assert.match(rule(".home .jnum"), /background:\s*var\(--tile\)/);
});
