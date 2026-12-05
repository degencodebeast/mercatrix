// /board: header on every view, then the view the hash names. Polls the agent every 10 s (the default tick).
import { h, flap, link } from "./dom.mjs";
import { createController } from "./controller.mjs";
import { splitRun, boardRows, pulse, staleness, stateReadout, parseHash, ROLE_SENTENCE } from "./model.mjs";
import { renderBoard } from "./views_board.mjs";
import { renderTry, renderRules, renderAudit } from "./views_panels.mjs";

const cfg = window.MX_CONFIG;
const POLL_MS = 10_000;
const STALE_CHECK_MS = 5_000;
let data = null;
let view = "board";
let hashArg = null;
let wantSeq = null;
let drawn = false;

function readHash() {
  const p = parseHash(location.hash);
  view = p.view;
  hashArg = p.view === "rules" ? p.arg : null;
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
  if (view === "board" && run.decisions.length) {
    selRec = run.decisions.find((d) => d.seq === wantSeq) ?? run.decisions[run.decisions.length - 1];
  }
  return { cfg, data, run, rows, selRec, stale: st };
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
  const ro = stateReadout(d.starting ? null : status, d.starting, Date.now());
  const stale = ctx.stale.stale && status !== null;
  const stateEl = [h("span", { class: "label" }, "Trading state"),
    ro.flap ? flap(ro.word, { size: "m", accent: ro.accent }) : h("span", { class: ro.accent ? "accent" : "", style: "font-size:21px;font-weight:700" }, ro.word),
    h("span", { class: ro.flap ? "" : "small" }, ro.line), ro.flap ? h("span", { class: "small" }, `cause: ${ro.cause}`) : null];
  const asOf = stale ? ` as of ${ctx.stale.asOf ?? "unknown time"}` : "";
  const facts = status && !d.starting ? [
    ["capital", `USD ${status.capital_used_usd} of ${status.capital_cap_usd}`], ["breaker trips", status.breaker_trips],
    ["open orders", status.open_orders], ["last HCS record", status.last_hcs_sequence ?? "none"], ["LLM spend", `USD ${status.llm_spent_usd}`],
  ] : [];
  const nav = [["board", "Board", "#board"], ["try", "Judge try", "#try"], ["rules", "Rule diff", "#rules"], ["audit", "Audit", "#audit"]];
  const top = stale ? h("div", { class: "banner loud", role: "alert", id: "stale-banner" }, p.text, ". Every live value below is from the last status and is not current.") : null;
  return h("header", { class: "hdr" }, top,
    h("div", { class: "hdr-row" },
      h("a", { class: "wordmark", href: "/" }, "MERCATRIX"), ...labels,
      h("span", { class: "small", style: "margin-left:auto" }, "UTC ", h("b", { id: "clock", class: "mono" }, new Date().toISOString().slice(11, 19))),
      h("span", { class: "small" }, "run ", h("b", { class: "mono", id: "run-id" }, run.config?.rec.ri ?? "none")),
      h("a", { class: "small", href: "#audit" }, live ? `${run.total} records on Hedera` : `${run.total} records in the PAPER log`)),
    h("p", { class: "role" }, ROLE_SENTENCE),
    h("nav", { class: "nav", "aria-label": "Views" }, nav.map(([id, text, href]) => h("a", { href, ...(view === id ? { "aria-current": "page" } : {}) }, text))),
    h("div", { class: "state-row", role: "status", "aria-label": "Trading state" }, ...stateEl,
      h("span", { class: `pulse${p.kind === "warn" ? " warn" : ""}`, id: "pulse" }, p.text)),
    facts.length ? h("div", { class: `facts${stale ? " stale" : ""}` }, facts.map(([k, v]) => h("span", {}, `${k} `, h("b", {}, String(v)), asOf))) : null,
    d.errors.length ? h("div", { class: "banner" }, d.errors.map((e) => h("div", {}, `Read problem: ${e}`))) : null,
    d.behind ? h("div", { class: "banner" }, "Catching up on records from the mirror node. The newest may arrive on the next poll.") : null,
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

const startedAt = (d) => {
  const t = splitRun(d.rows).config?.rec.t;
  return t ? Date.parse(t) : firstSeenStarting();
};
const ctl = createController({
  cfg, fetchFn: (url, init) => fetch(url, init), startedAt,
  render: async (d) => {
    data = d;
    if (!drawn || view === "board" || view === "audit") { drawn = true; await render(); }
    else document.querySelector("#app .hdr")?.replaceWith(header(context())); // try and rules keep their page, the header stays true
    document.documentElement.setAttribute("data-ready", "1");
  },
});

readHash();
window.addEventListener("hashchange", async () => { readHash(); if (data) await render(); });
setInterval(() => { const c = document.getElementById("clock"); if (c) c.textContent = new Date().toISOString().slice(11, 19); }, 1000);
setInterval(() => ctl.refresh(), POLL_MS);
setInterval(() => ctl.tick(), STALE_CHECK_MS); // F1: re-check staleness whatever the polls do
ctl.refresh();
