// Design 4d item 7: the list tables show the plain why; the raw record text sits behind a closed "record text" disclosure.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const V = await import("../js/views_board.mjs");

const rec = (k, extra = {}) => ({ k, m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", ...extra });
const RAW_QUOTE = "[raw] F 40.0c u 2.0c delta 3.0c size x gap 1.23; bid 38.0c ask 42.0c";
const rows = [
  { seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T13:00:00Z" } },
  { seq: 2, rec: rec("quote", { f: 40, u: 2, b: 38, a: 42, code: "quote", why: RAW_QUOTE }) },
  { seq: 3, rec: rec("hold", { f: 40, u: 2, code: "would_cross", why: "raw would_cross text; Hedge: skipped, below minimum (USD 2)" }) },
  { seq: 4, rec: rec("hold", { f: 40, u: 2, code: "would_cross", why: "raw only" }) },
  { seq: 5, rec: rec("hold", { f: 40, u: 2, code: "would_cross", why: "x; Hedge: skipped, no hedge venue" }) },
  { seq: 6, rec: rec("refuse", { mc: "DIFFERENT", rph: "cancel", why: "cancelled bid 28c; rules differ" }) },
];
const status = { trading_state: "ACTIVE", at: "2026-12-05T14:00:21Z", markets: [{ market: "mA", title: "Alpha market", best_bid: 400000, best_ask: 500000, fair: 0.4, u: 0.02, foreign: [] }] };
const ctxFor = (MODE = "PAPER") => { const run = M.splitRun(rows); return { cfg: { MODE }, data: { starting: false, status, rows }, run, rows: M.boardRows(status, run.decisions), selRec: null, recMissing: false, stale: { stale: false }, baseUrl: "x" }; };
const trOf = (el, seq) => { let hit = null; walk(el, (n) => { if (n.tag === "tr" && n.attrs?.["data-seq"] === String(seq)) hit = n; }); return hit; };
const cells = (tr) => { const out = []; walk(tr, (n) => { if (n.tag === "td" && n.className === "whycell") out.push(n); }); return out[0]; };
const details = (el) => { const out = []; walk(el, (n) => { if (n.tag === "details") out.push(n); }); return out; };

for (const [name, render] of [["feed", (c) => V.renderFeed(c, "all")], ["receipts", (c) => V.renderReceiptsList(c)]]) {
  test(`item 7 (${name}): the plain sentence shows, the raw text is behind a closed record text disclosure`, () => {
    const tr = trOf(render(ctxFor()), 2);
    const cell = cells(tr);
    const plain = M.whySentence(rows[1].rec, "Alpha market", null);
    assert.ok(textOf(cell).includes(plain), "plain sentence");
    const d = details(cell);
    assert.equal(d.length, 1);
    assert.equal(d[0].attrs.open, undefined, "closed by default");
    assert.match(textOf(d[0].children[0]), /record text/i);
    assert.ok(textOf(d[0]).includes(RAW_QUOTE), "raw why reachable in the DOM");
    // the raw text is not in the visible sentence part
    const visible = cell.children.filter((c) => c.tag !== "details").map(textOf).join("");
    assert.ok(!visible.includes("delta 3.0c"), "no raw numbers outside the disclosure");
  });

  test(`item 7 (${name}): a Hedge line only when the record stores a Hedge clause, built from that clause`, () => {
    const el = render(ctxFor());
    assert.match(textOf(cells(trOf(el, 3))), /No offsetting trade: the amount is under USD 2\./);
    assert.match(textOf(cells(trOf(el, 5))), /No offsetting trade: no market to trade it on\./);
    for (const seq of [2, 4, 6]) assert.ok(!/hedge/i.test(textOf(cells(trOf(el, seq)).children.filter((c) => c.tag !== "details").map(textOf).join(""))), `no hedge line for #${seq}`);
  });
}

test("item 7: hedgeLine reads only the stored clause", () => {
  assert.equal(M.hedgeLine({ why: "x; Hedge: skipped, below minimum (USD 2)" }), "No offsetting trade: the amount is under USD 2.");
  assert.equal(M.hedgeLine({ why: "x; Hedge: skipped, below minimum (USD 3.5)" }), "No offsetting trade: the amount is under USD 3.5.");
  assert.equal(M.hedgeLine({ why: "Hedge: skipped, no hedge venue" }), "No offsetting trade: no market to trade it on.");
  assert.equal(M.hedgeLine({ why: "nothing about it" }), null);
  assert.equal(M.hedgeLine({}), null);
});

test("item 7: every number in the plain line is a record field", () => {
  const cell = textOf(cells(trOf(V.renderFeed(ctxFor(), "all"), 2)));
  const plainOnly = cell.replace(RAW_QUOTE, "");
  const nums = [...plainOnly.matchAll(/\d+(?:\.\d+)?/g)].map((m) => Number(m[0]));
  const fields = [40, 2, 38, 42];
  for (const n of nums) assert.ok(fields.includes(n), `${n} is not a field of the record`);
});

test("item 7: a cancel record keeps its cancel words in the list; PAPER wording rules hold", () => {
  const paper = textOf(V.renderFeed(ctxFor("PAPER"), "all")) + textOf(V.renderReceiptsList(ctxFor("PAPER")));
  assert.match(paper, /cancelled bid 28c/);
  assert.ok(!/\bHCS\b|\bLLM\b/.test(paper), "no HCS or LLM wording in PAPER lists");
  assert.ok(!/HEDERA TX/.test(paper));
});

test("item 7 F1: a click on the record text summary or its raw text leaves the Receipts hash alone; a row click still opens", () => {
  globalThis.location = { hash: "" };
  const tr = trOf(V.renderReceiptsList(ctxFor()), 2);
  const d = details(tr)[0];
  assert.ok(d.listeners.click, "the disclosure stops clicks at its own edge");
  const bubble = (target) => { const e = { target, stopped: false, stopPropagation() { this.stopped = true; }, preventDefault() {} }; d.listeners.click(e); if (!e.stopped) tr.listeners.click(e); };
  bubble(d.children[0]); // the summary
  bubble(d.children[1]); // the raw text
  assert.equal(globalThis.location.hash, "", "no navigation from inside the disclosure");
  // a target that sits inside details, if a click ever reaches the row, is ignored too
  tr.listeners.click({ target: { tag: "span", closest: (sel) => (/details/.test(sel) ? {} : null) }, preventDefault() {} });
  assert.equal(globalThis.location.hash, "");
  tr.listeners.click({ target: tr, preventDefault() {} });
  assert.equal(globalThis.location.hash, "#receipt=2", "a plain row click opens the receipt");
});

test("item 7 N1: a Pull or Hold with a code outside the reason table does not show its raw text twice", () => {
  const rec = { k: "pull", m: "mA", ri: "r1", t: "2026-12-05T14:00:00Z", code: "stale_reference", why: "stale reference: deribit:BTC-X (venue time)" };
  const run = M.splitRun([...rows, { seq: 7, rec }]);
  const c = { ...ctxFor(), run, rows: M.boardRows(status, run.decisions) };
  for (const el of [V.renderFeed(c, "all"), V.renderReceiptsList(c)]) {
    const cell = cells(trOf(el, 7));
    const visible = cell.children.filter((n) => n.tag !== "details").map(textOf).join("");
    assert.ok(!visible.includes("stale reference: deribit"), "plain part has no raw text");
    assert.match(visible, /We pulled our orders on /);
    assert.ok(textOf(details(cell)[0]).includes("stale reference: deribit:BTC-X"), "raw text reachable in the disclosure");
  }
  assert.ok(M.whySentence(rec, "T", null).includes("Deribit has no fresh price, so we pulled our orders."), "the sentence names the stale source in plain words (the raw text stays in the disclosure)");
});

test("feed and Receipts Why cells name the market once, by its short line, never the full question", () => {
  const FULL = "Will Bitcoin (BTC) be at or above $60,000 on December 16, 2026 at 18:00 UTC?";
  const st = { ...status, markets: [{ ...status.markets[0], title: FULL }] };
  const run = M.splitRun(rows);
  const c = { ...ctxFor(), data: { starting: false, status: st, rows }, rows: M.boardRows(st, run.decisions) };
  for (const el of [V.renderFeed(c, "all"), V.renderReceiptsList(c)]) {
    const cell = textOf(cells(trOf(el, 3)));
    assert.ok(cell.includes("“Bitcoin (BTC) at or above USD 60,000 on December 16”"), cell);
    assert.ok(!cell.includes("Will Bitcoin") && !cell.includes("18:00 UTC?"), "no full question in the cell");
    assert.equal(cell.split("Bitcoin (BTC)").length - 1, 1, "once");
  }
  // a market with no title in the status keeps the short market id, as before
  const noTitle = V.renderFeed({ ...ctxFor(), rows: M.boardRows({ ...status, markets: [] }, run.decisions) }, "all");
  assert.ok(textOf(cells(trOf(noTitle, 3))).includes("We held on market"), textOf(cells(trOf(noTitle, 3))));
});
