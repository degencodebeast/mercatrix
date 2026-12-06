// Hotfix: with cleanUrls on, a rewrite to "/board.html" is answered with a 308 redirect to "/board" and never served, so every app path was a 404 on Vercel.
// A rewrite must point at the clean path "/board". Every path the router knows needs a rewrite.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const vercel = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
const matches = (source, path) => new RegExp(`^${source.replace(/:[A-Za-z]+\*/g, ".*").replace(/:[A-Za-z]+/g, "[^/]+")}$`).test(path);

test("with cleanUrls on, no rewrite destination ends in .html", () => {
  assert.equal(vercel.cleanUrls, true);
  for (const w of vercel.rewrites) assert.ok(!/\.html$/.test(w.destination), `${w.source} -> ${w.destination}: a .html destination is redirected, not served`);
});

test("every rewrite serves the board page by its clean path", () => {
  for (const w of vercel.rewrites) assert.equal(w.destination, "/board", w.source);
});

test("every app path the router knows has a rewrite: the view ids, /rules/<market>, /receipts/<seq>", () => {
  const paths = [...M.VIEW_IDS.map((id) => `/${id}`), ...Object.keys(M.VIEW_ALIASES).map((a) => `/${a}`), "/rules/mkt-1", "/receipts/3708"];
  for (const p of paths) assert.ok(vercel.rewrites.some((w) => matches(w.source, p)), `no rewrite for ${p}`);
  // the router agrees with the paths: each one maps to a view
  assert.equal(M.parseLocation("/receipts/3708", "").card, 3708);
  assert.equal(M.parseLocation("/rules/mkt-1", "").arg, "mkt-1");
  for (const id of M.VIEW_IDS) assert.equal(M.parseLocation(`/${id}`, "").view, id);
});
