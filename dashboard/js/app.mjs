// /board: header on every view, then the view the hash names. Polls the agent every 10 s (the default tick).
import { h, flap, link } from "./dom.mjs";
import { loadAll } from "./data.mjs";
import { splitRun, boardRows, pulse, ROLE_SENTENCE, ACCENT_KINDS, shortMarket } from "./model.mjs";
import { renderBoard } from "./views_board.mjs";
import { renderTry, renderRules, renderAudit } from "./views_panels.mjs";

const cfg = window.MX_CONFIG;
const POLL_MS = 10_000;
const STATE_LINE = {
  ACTIVE: "Quoting inside the limits.",
  REDUCING: "No new risk. Only cutting what is open.",
  HALTED: "Stopped. Every market is pulled. An operator must act.",
};

let data = null;
let view = "board";
let hashArg = null;

function parseHash() {
  const raw = decodeURIComponent(location.hash.replace(/^#/, ""));
  const [name, ...rest] = raw.split("=");
  view = ["try", "rules", "audit"].includes(name) ? name : "board";
  hashArg = name === "receipt" || name === "rules" ? rest.join("=") : null;
  if (name === "receipt") view = "board";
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
  const rows = boardRows(data.status, run.decisions);
  let selRec = null;
  if (view === "board" && run.decisions.length) {
    const want = /^receipt=/.test(decodeURIComponent(location.hash.replace(/^#/, ""))) ? Number(hashArg) : null;
    selRec = run.decisions.find((d) => d.seq === want) ?? run.decisions[run.decisions.length - 1];
  }
  return { cfg, data, run, rows, selRec };
}

function header(ctx) {
  const { run, data: d } = ctx;
  const status = d.status;
  const startedAt = run.config?.rec.t ? Date.parse(run.config.rec.t) : firstSeenStarting();
  const p = pulse(d.starting ? { state: "starting" } : status, startedAt, Date.now());
  const live = cfg.MODE === "LIVE";
  const labels = [
    h("span", { class: `tag ${live ? "solid" : "dashed"}` }, live ? "LIVE" : "PAPER"),
    h("span", { class: "tag" }, "EXPERIMENTAL"),
    h("span", { class: "tag" }, "NOT_PROVEN_EDGE"),
    h("span", { class: "tag dashed" }, live ? "read from the mirror node" : "local PAPER log, not on Hedera"),
  ];
  let stateEl;
  if (d.starting) stateEl = [h("span", { class: "label" }, "Trading state"), h("span", { style: "font-size:21px;font-weight:700" }, "STARTING"), h("span", { class: "small" }, "no data yet: the agent has not ticked")];
  else if (status?.trading_state) {
    const ts = status.trading_state;
    stateEl = [h("span", { class: "label" }, "Trading state"), flap(ts, { size: "m", accent: ts !== "ACTIVE" }),
      h("span", {}, STATE_LINE[ts] ?? ""), h("span", { class: "small" }, `cause: ${status.cause ?? "none"}`)];
  } else stateEl = [h("span", { class: "label" }, "Trading state"), h("span", { class: "small" }, "unknown: no status from the agent")];
  const facts = status && !d.starting ? [
    ["capital", `USD ${status.capital_used_usd} of ${status.capital_cap_usd}`], ["breaker trips", status.breaker_trips],
    ["open orders", status.open_orders], ["last HCS record", status.last_hcs_sequence ?? "none"], ["LLM spend", `USD ${status.llm_spent_usd}`],
  ] : [];
  const nav = [["board", "Board", "#board"], ["try", "Judge try", "#try"], ["rules", "Rule diff", "#rules"], ["audit", "Audit", "#audit"]];
  return h("header", { class: "hdr" },
    h("div", { class: "hdr-row" },
      h("a", { class: "wordmark", href: "/" }, "MERCATRIX"), ...labels,
      h("span", { class: "small", style: "margin-left:auto" }, "UTC ", h("b", { id: "clock", class: "mono" }, new Date().toISOString().slice(11, 19))),
      h("span", { class: "small" }, "run ", h("b", { class: "mono", id: "run-id" }, run.config?.rec.ri ?? "none")),
      h("a", { class: "small", href: "#audit" }, live ? `${run.total} records on Hedera` : `${run.total} records in the PAPER log`)),
    h("p", { class: "role" }, ROLE_SENTENCE),
    h("nav", { class: "nav", "aria-label": "Views" }, nav.map(([id, text, href]) => h("a", { href, ...(view === id ? { "aria-current": "page" } : {}) }, text))),
    h("div", { class: "state-row", role: "status", "aria-label": "Trading state" }, ...stateEl,
      h("span", { class: `pulse${p.kind === "warn" ? " warn" : ""}`, id: "pulse" }, p.text)),
    facts.length ? h("div", { class: "facts" }, facts.map(([k, v]) => h("span", {}, `${k} `, h("b", {}, String(v))))) : null,
    d.errors.length ? h("div", { class: "banner" }, d.errors.map((e) => h("div", {}, `Read problem: ${e}`))) : null,
    d.truncated ? h("div", { class: "banner" }, "The mirror-node read stopped early (page cap). Counts may be low.") : null,
    run.config ? null : h("div", { class: "banner" }, "No config record yet. No run is shown."));
}

async function render() {
  const ctx = context();
  const app = document.getElementById("app");
  const body = h("main", { class: "wrap" });
  let content;
  if (view === "try") content = renderTry(ctx);
  else if (view === "rules") content = await renderRules(ctx, hashArg);
  else if (view === "audit") content = await renderAudit(ctx);
  else content = renderBoard(ctx);
  body.append(content, h("footer", { class: "site" }, h("span", {}, "Built on Hedera"), cfg.REPO_URL ? link(cfg.REPO_URL, "Repo") : h("span", {}, "Repo link not set"),
    h("span", {}, "No edge is proven. This page shows decisions, not profit.")));
  const hdr = h("div", { class: "wrap" }, header(ctx));
  app.replaceChildren(hdr, body);
}

async function refresh(first) {
  try { data = await loadAll(cfg); } catch (e) { data = { mode: cfg.MODE, rows: [], status: null, starting: false, errors: [String(e.message ?? e)], truncated: false }; }
  if (first || view === "board" || view === "audit") await render();
  document.documentElement.setAttribute("data-ready", "1");
}

parseHash();
window.addEventListener("hashchange", async () => { parseHash(); if (data) await render(); });
setInterval(() => { const c = document.getElementById("clock"); if (c) c.textContent = new Date().toISOString().slice(11, 19); }, 1000);
setInterval(() => refresh(false), POLL_MS);
refresh(true);
