// /board: header on every view, then the view the hash names. Polls the agent every 10 s (the default tick).
import { h, link, keepOpen, redrawKeeping, scrollToNow } from "./dom.mjs";
import { isTourOpen, startTour } from "./tour.mjs";
import { renderHeader } from "./header.mjs";
import { renderFooter } from "./footer.mjs";
import { createController } from "./controller.mjs";
import { splitRun, boardRows, parseRec, pickRecord, staleness, parseLocation, redrawKey, holdRedraw, needsRedraw } from "./model.mjs";
import { renderBoard, renderLadders, renderReceiptsList, renderReceipt, setLive, refreshTimeline } from "./views_board.mjs";
import { createLive } from "./live.mjs";
import { renderVerify } from "./views_verify.mjs";
import { renderAsk } from "./views_ask.mjs";
import { renderTry, renderRules, renderAudit, renderProof, renderPolicy, renderProves } from "./views_panels.mjs";
import { topicCount } from "./data.mjs";

const cfg = window.MX_CONFIG;
const POLL_MS = 10_000;
const STALE_CHECK_MS = 5_000;
const PAGE_OPENED_MS = Date.now(); // the page keeps its own open time: the timeline marks "you opened the page"
let data = null;
let view = "board";
let hashArg = null;
let cardSeq = null;
let wantSeq = null;
let wantRec = parseRec(globalThis.location?.search); // ?rec=<seq> deep link; the #receipt=<seq> hash wins; the first hashchange drops it
let drawn = false;
let lastKey = null;

function readHash() {
  const p = parseLocation(location.pathname, location.hash);
  view = p.view;
  hashArg = p.view === "rules" || p.view === "receipts" ? p.arg : null;
  cardSeq = p.card ?? null; // #receipts=<seq> or /receipts/<seq>: one receipt alone, as a full card
  wantSeq = p.receipt;
}

function firstSeenStarting() {
  const k = "mx_starting_since";
  try {
    const v = sessionStorage.getItem(k);
    if (v) return Number(v);
    sessionStorage.setItem(k, String(Date.now()));
  } catch { /* storage blocked: fall through */ }
  return Date.now();
}

function context() {
  const run = splitRun(data.rows);
  const st = data.status ? staleness(data.status, Date.now()) : { stale: false, asOf: null };
  const rows = boardRows(data.status, run.decisions, st);
  let selRec = null;
  let recMissing = false;
  if (view === "receipts" && cardSeq !== null) selRec = run.decisions.find((d) => d.seq === cardSeq) ?? null;
  if (view === "board") {
    // #receipt=<seq> wins over ?rec=<seq>; an unknown #receipt falls back quietly, an unknown ?rec says "no such record"
    const pick = pickRecord(run.decisions, wantSeq ?? wantRec);
    selRec = pick.selRec;
    recMissing = pick.missing && wantSeq === null;
  }
  const baseUrl = globalThis.location ? `${location.origin ?? ""}${location.pathname ?? ""}` : "";
  return { cfg, data, run, rows, selRec, recMissing, stale: st, baseUrl, openedMs: PAGE_OPENED_MS, receiptsMarket: view === "receipts" ? hashArg : null };
}

const isStale = () => Boolean(data.status && staleness(data.status, Date.now()).stale);
const startedFor = () => (data.starting || !splitRun(data.rows).config ? firstSeenStarting() : Date.parse(splitRun(data.rows).config.rec.t));
const headerEl = (ctx) => renderHeader(ctx, view, startedFor(), Date.now());

let drawnView = null;
async function render() {
  const ctx = context();
  const app = document.getElementById("app");
  const body = h("main", { class: "wrap" });
  let content;
  if (view === "try") content = renderTry(ctx);
  else if (view === "rules") content = await renderRules(ctx, hashArg);
  else if (view === "audit") content = await renderAudit(ctx);
  else if (view === "proof") content = renderProof(ctx);
  else if (view === "policy") content = renderPolicy(ctx);
  else if (view === "proves") content = renderProves();
  else if (view === "verify") content = await renderVerify(ctx);
  else if (view === "markets") content = renderLadders(ctx);
  else if (view === "receipts" && cardSeq !== null) content = ctx.selRec ? h("div", {}, h("p", { class: "small" }, link("#receipts", "All receipts")), renderReceipt(ctx, { detailOnly: false })) : h("p", { class: "banner", role: "status" }, "no such record");
  else if (view === "receipts") content = renderReceiptsList(ctx);
  else content = h("div", {}, renderBoard(ctx), renderAsk(ctx));
  body.append(content, renderFooter({ cfg, run: ctx.run, status: data.status, onTour: view === "board" ? () => startTour({ mode: cfg.MODE, count: data?.count ?? null }) : null }));
  const hdr = h("div", { class: "wrap" }, headerEl(ctx));
  lastKey = redrawKey(view, data, ctx.stale.stale);
  const sameView = drawnView === view;
  drawnView = view;
  await redrawKeeping(app, async () => app.replaceChildren(hdr, body), sameView);
  scrollToNow(app);
}

const startedAt = (d) => {
  const t = splitRun(d.rows).config?.rec.t;
  return t ? Date.parse(t) : firstSeenStarting();
};
setLive(createLive({ cfg, fetchFn: (url, init) => fetch(url, init), onChange: refreshTimeline,
  reduced: Boolean(globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches) }));
const ctl = createController({
  cfg, fetchFn: (url, init) => fetch(url, init), startedAt,
  render: async (d) => {
    data = d;
    if (view === "audit" && cfg.MODE === "LIVE") {
      try { data.topicCount = await topicCount(cfg); data.topicError = null; } catch (e) { data.topicCount = null; data.topicError = String(e.message ?? e); }
    }
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName ?? "");
    const reading = drawn && holdRedraw({ scrollY: globalThis.window?.scrollY ?? 0, typing, tour: isTourOpen() });
    if (!reading && needsRedraw({ drawn, view, lastKey, data, stale: isStale() })) { drawn = true; await render(); }
    else await keepOpen(document.getElementById("app"), async () => document.querySelector("#app .hdr")?.replaceWith(headerEl(context()))); // same data: the page stays, the header stays true
    document.documentElement.setAttribute("data-ready", "1");
  },
});

readHash();
window.addEventListener("hashchange", async () => { wantRec = null; if (location.search) history.replaceState(null, "", location.pathname + location.hash); readHash(); if (data) await render(); });
setInterval(() => { const c = document.getElementById("clock"); if (c) c.textContent = new Date().toISOString().slice(11, 19); }, 1000);
setInterval(() => ctl.refresh(), POLL_MS);
setInterval(() => ctl.tick(), STALE_CHECK_MS); // F1: re-check staleness whatever the polls do
ctl.refresh();
