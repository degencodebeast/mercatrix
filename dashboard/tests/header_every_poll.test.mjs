// Ticket 25 item 4 (required): two polls where only source_ages_s and loss_today_usd change. The board BODY is not redrawn,
// and the HEADER text shows the new values. Drives the real app.mjs poll with a small fake page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

const { FEl } = installFakeDom();
globalThis.matchMedia = () => ({ matches: false });

const isoNow = () => new Date().toISOString();
const recs = [{ seq: 1, rec: { k: "config", ri: "r1", t: "2026-12-05T14:00:00Z" } }, { seq: 2, rec: { k: "hold", ri: "r1", m: "m1", t: "2026-12-05T14:00:10Z", code: "would_cross" } }];
let ages = { deribit: 4 };
let loss = 0;
const status = () => ({ trading_state: "ACTIVE", at: isoNow(), capital_used_usd: 0, capital_cap_usd: 4, breaker_trips: 0, open_orders: 0,
  markets: [{ market: "m1", title: "Will X", fair: 0.4 }], source_ages_s: ages, loss_today_usd: loss, llm_spent_usd: 0.1, books: {}, ref_prices: {} });

const collect = (root, pick) => { const out = []; walk(root, (n) => { if (pick(n)) out.push(n); }); return out; };
const app = new FEl("div");
app.replaceChildren = (...kids) => { app.children = kids; app.redraws += 1; };
app.redraws = 0;
app.querySelectorAll = (sel) => collect(app, (n) => sel === "details" ? n.tag === "details" : false);
app.querySelector = (sel) => collect(app, (n) => sel === ".hdr" && String(n.className).split(" ").includes("hdr"))[0] ?? null;
const hdrNow = () => collect(app, (n) => String(n.className).split(" ").includes("hdr"))[0];
const attach = (el) => { el.replaceWith = (next) => { const swap = (p) => { const i = p.children.indexOf(el); if (i >= 0) { p.children[i] = next; return true; } return (p.children ?? []).some((c) => c.children && swap(c)); }; swap(app); }; return el; };

test("25-4: a poll that changes only source ages and loss redraws no body, and the header shows the new values", async () => {
  const timers = [];
  globalThis.setInterval = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  globalThis.setTimeout = () => 0;
  globalThis.window = { MX_CONFIG: { MODE: "PAPER", API_BASE_URL: "http://agent" }, addEventListener() {} };
  globalThis.location = { hash: "", search: "", origin: "http://x", pathname: "/board" };
  globalThis.sessionStorage = { getItem: () => null, setItem() {} };
  const docEl = new FEl("html");
  globalThis.document.documentElement = docEl;
  globalThis.document.getElementById = (id) => (id === "app" ? app : null);
  globalThis.document.querySelector = (sel) => (sel === "#app .hdr" ? (() => { const el = hdrNow(); return el ? attach(el) : null; })() : null);
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => (String(url).endsWith("/records") ? recs : status()) });
  await import("../js/app.mjs");
  const poll = timers.find((t) => t.ms === 10000).fn;
  const settle = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
  await settle();
  assert.equal(app.redraws, 1, "the first poll draws the page");
  assert.match(textOf(hdrNow()), /read Deribit 4 s ago/);
  assert.match(textOf(hdrNow()), /loss today USD 0(?!\.)/);

  ages = { deribit: 14 }; loss = 0.5;
  poll(); await settle();
  assert.equal(app.redraws, 1, "same board data: the body is not drawn again");
  assert.match(textOf(hdrNow()), /read Deribit 14 s ago/);
  assert.match(textOf(hdrNow()), /loss today USD 0\.5/);

  ages = { deribit: 24 }; loss = 1.25;
  poll(); await settle();
  assert.equal(app.redraws, 1);
  assert.match(textOf(hdrNow()), /read Deribit 24 s ago/);
  assert.match(textOf(hdrNow()), /loss today USD 1\.25/);
});
