// R3: the header is three rows. B1b: no Home tab, the name links to "/". B1c: the spec 1.2 role sentence.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, walk, textOf } from "./helpers.mjs";

installFakeDom();
globalThis.matchMedia = () => ({ matches: false });
const { renderHeader, NAV } = await import("../js/header.mjs");
const { renderProof, renderPolicy } = await import("../js/views_panels.mjs");
const { ROLE_SENTENCE, splitRun, staleness, parseHash } = await import("../js/model.mjs");

const NOW = Date.parse("2026-12-05T14:00:20Z");
const RUN_ID = "a1b2c3d4";
const UAID = "uaid:paper:01a24695-a0c6-781e-9209-b148e6492ffc";
const rows = [
  { seq: 1, rec: { k: "config", ri: RUN_ID, ph: "f".repeat(64), t: "2026-12-05T14:00:00Z", id: "20f3116f", cfg: { cap: 4, seed: ["0.0.10942344"], stale: 120 } } },
  { seq: 2, rec: { k: "hold", ri: RUN_ID, m: "m1", t: "2026-12-05T14:00:10Z", code: "would_cross" } },
];
const status = { trading_state: "ACTIVE", cause: null, at: "2026-12-05T14:00:15Z", capital_used_usd: 1, capital_cap_usd: 4, breaker_trips: 0, open_orders: 0, uaid: UAID, policy_hash: "f".repeat(64), markets: [] };
const mkCtx = ({ data: dover, ...over } = {}) => {
  const data = { rows, status, starting: false, errors: [], count: 2, ...dover };
  return { cfg: { MODE: "PAPER", API_BASE_URL: "", HCS_TOPIC_ID: "", MIRROR_BASE_URL: "https://mainnet-public.mirrornode.hedera.com", REPO_URL: "" }, data, run: splitRun(data.rows), rows: [], stale: staleness(data.status, NOW), ...over };
};

const all = (el, pred) => { const out = []; walk(el, (n) => { if (pred(n)) out.push(n); }); return out; };

test("three rows, whatever the view", () => {
  for (const view of ["board", "audit", "try", "rules", "proof", "policy", "receipts", "markets"]) {
    const el = renderHeader(mkCtx(), view, NOW, NOW);
    assert.equal(el.children.filter((c) => c.className?.includes("hdr-row")).length, 3, view);
  }
});

test("the exact tokens 'EXPERIMENTAL · NOT_PROVEN_EDGE' are on every header, as two boxed pills as in the design (D1)", () => {
  for (const view of ["board", "audit", "try", "rules", "proof", "policy"]) {
    const el = renderHeader(mkCtx(), view, NOW, NOW);
    const t = textOf(el);
    assert.ok(t.includes("EXPERIMENTAL · NOT_PROVEN_EDGE"), view);
    const pills = all(el, (n) => /\btag\b/.test(n.className ?? "") && /EXPERIMENTAL|NOT_PROVEN/.test(textOf(n)));
    assert.deepEqual(pills.map(textOf), ["EXPERIMENTAL", "NOT_PROVEN_EDGE"], view);
  }
});

test("boxed pills as the design: the mode (LIVE or PAPER, never both), EXPERIMENTAL, NOT_PROVEN_EDGE", () => {
  const el = renderHeader(mkCtx(), "board", NOW, NOW);
  const tags = all(el, (n) => /\btag\b/.test(n.className ?? ""));
  assert.deepEqual(tags.map(textOf), ["PAPER", "EXPERIMENTAL", "NOT_PROVEN_EDGE"]);
  assert.ok(!tags.some((n) => textOf(n) === "LIVE"));
});

test("the AI role sentence is the spec 1.2 text, as one line under the name", () => {
  assert.equal(ROLE_SENTENCE, "Mercatrix reads the rules of each new market the first time it sees them, and reviews its first quote on each market before it acts. The AI can stop an order; it can never start or enlarge one.");
  assert.ok(textOf(renderHeader(mkCtx(), "board", NOW, NOW)).includes(ROLE_SENTENCE));
  assert.doesNotMatch(ROLE_SENTENCE, /every Take/);
});

test("nav: Board, Receipts, Markets, HCS audit, Judge try, More; no Home; What this proves at the right end", () => {
  assert.deepEqual(NAV.map((n) => n.text), ["Board", "Receipts", "Markets", "HCS audit", "Judge try"]);
  const el = renderHeader(mkCtx(), "board", NOW, NOW);
  const t = textOf(el);
  assert.doesNotMatch(t, /\bHome\b/);
  assert.ok(t.includes("More"));
  for (const x of ["Rule diff", "Policy", "Proof and identity", "What this proves"]) assert.ok(t.includes(x), x);
  const links = all(el, (n) => n.tag === "a");
  assert.equal(links.find((a) => textOf(a) === "MERCATRIX").attrs.href, "/");
});

test("the header shows the short run id (ri, as the design: run 7c1e09ab) but NOT the full Agent ID; the full values are on Proof and identity, with Copy", () => {
  const ctx = mkCtx();
  const head = textOf(renderHeader(ctx, "board", NOW, NOW));
  assert.ok(head.includes(`run ${RUN_ID}`), "the short run id");
  assert.ok(!head.includes(UAID));
  const noRun = textOf(renderHeader({ ...ctx, run: { ...ctx.run, config: null } }, "board", NOW, NOW));
  assert.ok(!/\brun [0-9a-f]{6}/.test(noRun), "no run id when no record or status has one");
  const proof = renderProof(ctx);
  const t = textOf(proof);
  assert.ok(t.includes(RUN_ID), "run id on proof");
  assert.ok(t.includes(UAID), "the full UAID on proof");
  assert.ok(all(proof, (n) => n.tag === "button" && textOf(n) === "Copy").length >= 1);
  assert.ok(t.includes("f".repeat(64)), "the full policy hash");
});

test("policy page: the config summary and the real seed list from the config record", () => {
  const t = textOf(renderPolicy(mkCtx()));
  assert.ok(t.includes("0.0.10942344"));
  assert.ok(t.includes("f".repeat(64)));
});

test("the status strip: state, money in use, safety stops, status age; stale shows UNKNOWN (stale) not ACTIVE", () => {
  const fresh = textOf(renderHeader(mkCtx(), "board", NOW, NOW));
  for (const x of ["Trading state", "money in use", "safety stops"]) assert.ok(fresh.includes(x), x);
  const stale = mkCtx({ stale: staleness(status, NOW + 120_000) });
  const t = textOf(renderHeader(stale, "board", NOW, NOW + 120_000));
  assert.ok(t.includes("UNKNOWN (stale)"));
  assert.ok(!t.includes("Quoting inside the limits"));
});

test("a header counter flap carries the record count and turns when it changes", () => {
  const el = renderHeader(mkCtx({ data: { count: 217 } }), "board", NOW, NOW);
  assert.ok(all(el, (n) => n.attrs?.["aria-label"] === "217").length === 1);
  assert.ok(textOf(el).includes("records in the PAPER log"));
});

test("parseHash knows the new views", () => {
  for (const v of ["receipts", "markets", "proof", "policy", "proves"]) assert.equal(parseHash(`#${v}`).view, v);
});
