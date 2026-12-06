// Ticket 31 (UI audit rows 21 and 11): app paths serve the board page; the Receipts click is bound to the record's seq.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { installFakeDom, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");
const vercel = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));

const matches = (source, path) => new RegExp(`^${source.replace(/:[A-Za-z]+\*/g, ".*").replace(/:[A-Za-z]+/g, "[^/]+")}$`).test(path);

test("31: vercel.json rewrites cover every view id the app knows", () => {
  assert.ok(M.VIEW_IDS.length >= 9);
  for (const id of M.VIEW_IDS) {
    const r = vercel.rewrites.find((w) => matches(w.source, `/${id}`));
    assert.ok(r, `no rewrite for /${id}`);
    assert.equal(r.destination, "/board.html");
  }
  assert.ok(vercel.rewrites.some((w) => matches(w.source, "/rules/mkt-1")), "a rule diff path with a market");
});

test("31: rewrites never name a real file or folder (read from the dashboard directory)", () => {
  const real = new Set(readdirSync(new URL("..", import.meta.url)).map((n) => n.replace(/\.[^.]+$/, "")).concat(readdirSync(new URL("..", import.meta.url))));
  for (const w of vercel.rewrites) {
    const first = w.source.split("/")[1];
    assert.ok(!real.has(first) || first === "board", `${w.source} names a real file or folder: ${first}`);
    assert.ok(!real.has(`${first}.html`) && !real.has(`${first}.mjs`), w.source);
  }
});

test("31: the app maps a path to its view, and the hash still wins", () => {
  assert.equal(M.parseLocation("/receipts", "").view, "receipts");
  assert.equal(M.parseLocation("/audit", "").view, "audit");
  assert.equal(M.parseLocation("/markets", "").view, "markets");
  assert.equal(M.parseLocation("/board", "").view, "board");
  assert.equal(M.parseLocation("/", "").view, "board");
  const r = M.parseLocation("/rules/mkt-1", "");
  assert.equal(r.view, "rules"); assert.equal(r.arg, "mkt-1");
  assert.equal(M.parseLocation("/receipts", "#audit").view, "audit");
  assert.equal(M.parseLocation("/receipts", "#board").view, "board");
  assert.equal(M.parseLocation("/board", "#receipts").view, "receipts");
  assert.equal(M.parseLocation("/receipts", "#receipt=7").receipt, 7);
});

const rec = (seq) => ({ seq, rec: { k: "hold", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", code: "would_cross" } });
const ctxOf = (seqs) => { const decisions = seqs.map(rec); return { run: { decisions }, rows: [{ market: "mA", title: "BTC" }] }; };
const rowsOf = (el) => { const out = []; walk(el, (n) => { if (n.tag === "tr" && n.attrs["data-seq"]) out.push(n); }); return out; };

test("31: a Receipts click opens the record's own seq; a reload with new records on top does not change it", () => {
  globalThis.location = { hash: "" };
  const first = rowsOf(V.renderReceiptsList(ctxOf([695, 696, 697, 698])));
  const row698 = first.find((n) => n.attrs["data-seq"] === "698");
  assert.ok(row698.listeners.click, "the row is clickable");
  row698.listeners.click({ target: row698, preventDefault() {} });
  assert.equal(globalThis.location.hash, "#receipt=698");
  // the list reloads with five newer records on top; the same record's row opens the same record
  const again = rowsOf(V.renderReceiptsList(ctxOf([695, 696, 697, 698, 699, 700, 701, 702, 703])));
  assert.equal(again[0].attrs["data-seq"], "703");
  const pos = again.findIndex((n) => n.attrs["data-seq"] === "698");
  assert.notEqual(pos, first.findIndex((n) => n.attrs["data-seq"] === "698"), "the row moved");
  globalThis.location.hash = "";
  again[pos].listeners.click({ target: again[pos], preventDefault() {} });
  assert.equal(globalThis.location.hash, "#receipt=698");
});

test("31: a redraw keeps the row the reader was looking at at the same height", async () => {
  const { redrawKeeping } = await import("../js/dom.mjs");
  const tops = { 698: 300 };
  const rowEl = (seq) => ({ getAttribute: () => String(seq), attrs: { "data-seq": String(seq) }, getBoundingClientRect: () => ({ top: tops[seq] }) });
  const root = { querySelectorAll: (sel) => (sel === "[data-seq]" ? [rowEl(698)] : []) };
  const scrolled = [];
  globalThis.window = { scrollY: 500, scrollTo: (x, y) => scrolled.push(y), scrollBy: (x, y) => scrolled.push(["by", y]) };
  await redrawKeeping(root, async () => { tops[698] = 460; }, true); // the row moved down 160 px under the reader
  assert.deepEqual(scrolled, [["by", 160]]);
});

test("31: at scrollY 0 the redraw does not anchor: the newest rows stay in view", async () => {
  const { redrawKeeping } = await import("../js/dom.mjs");
  const tops = { 698: 40 };
  const rowEl = (seq) => ({ getAttribute: () => String(seq), attrs: { "data-seq": String(seq) }, getBoundingClientRect: () => ({ top: tops[seq] }) });
  const root = { querySelectorAll: (sel) => (sel === "[data-seq]" ? [rowEl(698)] : []) };
  const scrolled = [];
  globalThis.window = { scrollY: 0, scrollTo: (x, y) => scrolled.push(["to", y]), scrollBy: (x, y) => scrolled.push(["by", y]) };
  await redrawKeeping(root, async () => { tops[698] = 148; }, true); // new rows added 108 px above it
  assert.deepEqual(scrolled, []);
});
