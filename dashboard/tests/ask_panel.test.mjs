// Ticket 19: the "Ask the agent" panel. It only POSTs a question to /ask and shows the reply as text with record links.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

const { FEl } = installFakeDom();
FEl.prototype.replaceChildren = function (...kids) { this.children = []; this.append(...kids); };
const { renderAsk, ASK_LABEL, AI_LABEL, resetAsk } = await import("../js/views_ask.mjs");

const PAPER = { cfg: { MODE: "PAPER", API_BASE_URL: "http://api.test" } };
const LIVE = { data: { rows: [{ seq: 41, rec: { k: "hold" }, consensus: "1765000041.000000002" }] }, cfg: { MODE: "LIVE", API_BASE_URL: "http://api.test", HCS_TOPIC_ID: "0.0.77", MIRROR_BASE_URL: "https://testnet.mirrornode.hedera.com" } };

const find = (root, pred) => { const out = []; walk(root, (n) => { if (pred(n)) out.push(n); }); return out; };
const button = (root, text) => find(root, (n) => n.tag === "button" && textOf(n) === text)[0];
const input = (root) => find(root, (n) => n.tag === "input")[0];
const reply = (status, body, headers = {}) => ({ ok: status >= 200 && status < 300, status, headers: { get: (k) => headers[k] ?? null }, json: async () => body });
const rig = (res) => { const calls = []; const fetchFn = async (url, init) => { calls.push({ url, init }); if (res instanceof Error) throw res; return res; }; return { calls, fetchFn }; };
const ask = async (root, q) => { input(root).value = q; await button(root, "Ask").listeners.click(); };

test("the label says what the panel is, in plain words, with no em dash", () => {
  resetAsk();
  assert.equal(ASK_LABEL, "Answers come from an AI reading this agent's public records. It cannot trade.");
  assert.ok(!ASK_LABEL.includes("—"));
  const root = renderAsk(PAPER, async () => reply(200, {}));
  assert.ok(textOf(root).includes(ASK_LABEL));
  assert.ok(!readFileSync(new URL("../js/views_ask.mjs", import.meta.url), "utf8").includes("—"));
});

test("Ask posts the question to /ask and shows the answer with record links (PAPER: board receipt links)", async () => {
  resetAsk();
  const { calls, fetchFn } = rig(reply(200, { answer: "It held BTC because the edge was small.", cited_seqs: [2, 5], cannot_answer: false, kind: "answer" }));
  const root = renderAsk(PAPER, fetchFn);
  await ask(root, "why did you hold BTC?");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://api.test/ask");
  assert.equal(calls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].init.body), { question: "why did you hold BTC?" });
  assert.ok(textOf(root).includes("It held BTC because the edge was small."));
  const links = find(root, (n) => n.tag === "a");
  assert.deepEqual(links.map((a) => [textOf(a), a.attrs.href]), [["#2", "#receipt=2"], ["#5", "#receipt=5"]]);
});

test("LIVE: each cited record links to its HashScan transaction", async () => {
  resetAsk();
  const { fetchFn } = rig(reply(200, { answer: "Yes.", cited_seqs: [41], cannot_answer: false, kind: "answer" }));
  const root = renderAsk(LIVE, fetchFn);
  await ask(root, "q");
  const a = find(root, (n) => n.tag === "a")[0];
  assert.match(a.attrs.href, /^https:\/\/hashscan\.io\/testnet\/transaction\/1765000041\.000000002$/);
});

test("answer text is text: markup in it never becomes an element", async () => {
  resetAsk();
  const { fetchFn } = rig(reply(200, { answer: "<img src=x onerror=alert(1)> <b>hi</b>", cited_seqs: [], cannot_answer: false, kind: "answer" }));
  const root = renderAsk(PAPER, fetchFn);
  await ask(root, "q");
  assert.ok(textOf(root).includes("<img src=x onerror=alert(1)>"));
  assert.equal(find(root, (n) => n.tag === "img" || n.tag === "b").length, 0);
});

test("cannot answer, budget used, rate limit and a down API each show a plain message", async () => {
  for (const [res, want] of [
    [reply(200, { answer: "I cannot answer that from my records.", cited_seqs: [], cannot_answer: true, kind: "cannot" }), "I cannot answer that from my records."],
    [reply(200, { answer: "Budget used for today. Try again after 00:00 UTC.", cited_seqs: [], cannot_answer: false, kind: "budget" }), "Budget used for today."],
    [reply(429, { detail: "rate limit" }, { "Retry-After": "17" }), "Wait 17 seconds"],
    [reply(500, {}), "HTTP 500"],
    [new Error("offline"), "Could not reach the agent API: offline"],
  ]) {
    resetAsk();
    const root = renderAsk(PAPER, rig(res).fetchFn);
    await ask(root, "q");
    assert.ok(textOf(root).includes(want), `${want} in ${textOf(root)}`);
    const links = find(root, (n) => n.tag === "a").map((a) => [textOf(a), a.attrs.href]);
    assert.deepEqual(links, want.startsWith("Budget used") ? [["HCS audit page", "#audit"]] : []);
  }
});

test("an empty question makes no call; the button is off while a call runs", async () => {
  resetAsk();
  const { calls, fetchFn } = rig(reply(200, { answer: "a", cited_seqs: [], cannot_answer: false, kind: "answer" }));
  const root = renderAsk(PAPER, fetchFn);
  await ask(root, "   ");
  assert.equal(calls.length, 0);
  let seenDisabled = null;
  let root2 = null;
  const slow = async () => { seenDisabled = button(root2, "Ask").disabled; return reply(200, { answer: "a", cited_seqs: [], cannot_answer: false, kind: "answer" }); };
  resetAsk();
  root2 = renderAsk(PAPER, slow);
  await ask(root2, "q");
  assert.equal(seenDisabled, true);
  assert.equal(button(root2, "Ask").disabled, false);
});

test("the same panel comes back on each board poll, so an answer is not wiped", async () => {
  resetAsk();
  const { fetchFn } = rig(reply(200, { answer: "kept", cited_seqs: [], cannot_answer: false, kind: "answer" }));
  const a = renderAsk(PAPER, fetchFn);
  await ask(a, "q");
  const b = renderAsk(PAPER, fetchFn);
  assert.equal(a, b);
  assert.ok(textOf(b).includes("kept"));
});

test("the panel can only POST /ask: no other endpoint is named", () => {
  const src = readFileSync(new URL("../js/views_ask.mjs", import.meta.url), "utf8");
  assert.deepEqual([...src.matchAll(/\/(stop|rearm|try|policy|order|cancel)\b/g)].map((m) => m[0]), []);
  assert.equal([...src.matchAll(/fetchFn\(/g)].length, 1);
});

test("each answer carries the label \"AI summary. Check the linked records.\"", async () => {
  resetAsk();
  const { fetchFn } = rig(reply(200, { answer: "It held.", cited_seqs: [2], cannot_answer: false, kind: "answer" }));
  const root = renderAsk(PAPER, fetchFn);
  assert.ok(!textOf(root).includes("AI summary. Check the linked records."));
  await ask(root, "q");
  assert.ok(textOf(root).includes("AI summary. Check the linked records."));
  assert.equal(AI_LABEL, "AI summary. Check the linked records.");
});

test("no_record answer shows the plain text with no links and no AI-summary claim", async () => {
  resetAsk();
  const { fetchFn } = rig(reply(200, { answer: "No record shows this.", cited_seqs: [], cannot_answer: false, kind: "no_record" }));
  const root = renderAsk(PAPER, fetchFn);
  await ask(root, "q");
  assert.ok(textOf(root).includes("No record shows this."));
  assert.equal(find(root, (n) => n.tag === "a").length, 0);
});

test("31: the Ask field is styled by classes only: board tokens, a shared height, a visible focus ring", () => {
  const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
  const root = renderAsk(PAPER, async () => reply(200, {}));
  let field = null, go = null;
  walk(root, (n) => { if (n.tag === "input") field = n; if (n.tag === "button" && textOf(n) === "Ask") go = n; });
  assert.match(field.className, /\bask-input\b/);
  assert.equal(field.attrs.style, undefined, "no inline style");
  assert.match(go.className, /\bask-go\b/);
  const rule = (sel) => new RegExp(`${sel.replace(/[.:()]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
  assert.match(rule(".ask-input"), /background:\s*var\(--board\)/);
  assert.match(rule(".ask-input"), /border:\s*1px solid/);
  assert.match(rule(".ask-input::placeholder"), /color:\s*var\(--flap-sub\)/);
  assert.match(rule(".ask-input:focus-visible"), /outline:\s*3px solid var\(--accent\)/);
  assert.match(rule(".ask-input, .ask-go"), /height:\s*38px/);
  assert.match(rule(".ask-input, .ask-go"), /border-radius:\s*2px/);
});
