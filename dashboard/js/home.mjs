// Home page at /: one screen. Everything shown is live or links to a real screen. The counter ticks on real reads only.
import { h, link, flap, counterFlap } from "./dom.mjs";
import { createController } from "./controller.mjs";
import { renderRunPanel } from "./run_panel.mjs";
import { splitRun, hashscanBase, pipelineFor, PIPELINE, staleness } from "./model.mjs";

const cfg = window.MX_CONFIG;
const live = cfg.MODE === "LIVE";
const HEADLINE = "The market maker that reads the fine print before it quotes.";
export const EXAMPLE =
  "Prism and Polymarket both list a Bitcoin 60k market for December. Prism's settles on the price at 18:00 UTC on Dec 16. Polymarket's pays if Bitcoin dips to 60k at any minute in December. Mercatrix reads both rules and refuses to copy the price.";

function pickLatest(run) {
  const reprices = run.decisions.filter((d) => d.rec.k === "reprice");
  return reprices.length ? reprices[reprices.length - 1] : run.decisions[run.decisions.length - 1] ?? null;
}

const MARK = { passed: "✓", skipped: "○", held: "▌", tripped: "✕", stopped: "✕", notreached: "·" };

function view(data) {
  const run = splitRun(data.rows);
  const hs = hashscanBase(cfg.MIRROR_BASE_URL);
  const pick = pickLatest(run);
  const counterLabel = live ? " records on Hedera" : " records in the local PAPER log (not on Hedera)";
  const counter = h("span", { class: "count", id: "count" },
    data.count === null ? h("span", {}, "record count unavailable")
      : live && cfg.HCS_TOPIC_ID ? link(`${hs}/topic/${cfg.HCS_TOPIC_ID}`, "") : h("span", {}),
  );
  const holder = counter.firstChild?.tagName === "A" ? counter.firstChild : counter;
  if (data.count !== null) holder.append(counterFlap(data.count, "s"), counterLabel);
  let checkStep;
  if (live && pick) {
    const url = pick.rec.tx ? `${hs}/transaction/${encodeURIComponent(pick.rec.tx)}` : `${hs}/topic/${cfg.HCS_TOPIC_ID}/message/${pick.seq}`;
    checkStep = h("li", {}, h("b", {}, "Check it on Hedera. "), link(url, pick.rec.tx ? "The on-chain cancel on HashScan" : `HCS record #${pick.seq} on HashScan`), " and its HCS record.");
  } else {
    checkStep = h("li", {}, h("b", {}, "Check it on Hedera. "), live ? "No decision record yet." : "Not available in PAPER mode: this log is local and not on Hedera.");
  }
  const halted = data.status?.trading_state === "HALTED" && !staleness(data.status, Date.now()).stale;
  const pipe = pick ? pipelineFor(pick.rec, pick.seq, cfg.MODE) : PIPELINE.map(([step, tag], i) => ({ step: i === 6 && !live ? "Record" : step, tag, status: "skipped", result: "" }));
  return h("div", { class: "wrap" },
    h("header", { class: "hdr home-hdr" }, h("div", { class: "hdr-row r1" }, h("div", { class: "line" },
      h("span", { class: "wordmark" }, "MERCATRIX"), h("span", { class: `tag ${live ? "solid" : "dashed"}` }, live ? "LIVE" : "PAPER"),
      h("span", { class: "quiet" }, "EXPERIMENTAL · NOT_PROVEN_EDGE"),
      h("span", { class: "right small" }, "UTC ", h("b", { id: "clock", class: "mono" }, new Date().toISOString().slice(11, 19)), counter)))),
    h("main", { class: "home" },
      h("h1", { "aria-label": HEADLINE }, h("span", { class: "h1-line", "aria-hidden": "true" }, "The market maker that"),
        h("span", { class: "flap-row", "aria-hidden": "true" }, ["READS", "THE", "FINE", "PRINT"].map((w) => flap(w, { size: "l" }))),
        h("span", { class: "h1-line", "aria-hidden": "true" }, "before it quotes.")),
      halted ? h("p", { class: "accent", id: "halted-line" }, "The agent is HALTED. Every market is pulled. The board still opens.") : null,
      h("p", { class: "one" }, `It prices Prism markets from bigger markets, places or refuses orders on its own, and records every decision ${live ? "on Hedera" : "in a PAPER log"}.`),
      h("p", { class: "example" }, EXAMPLE),
      h("div", { class: "cta" }, h("a", { class: "btn", href: "/board" }, "Enter the live board")),
      h("div", { class: "grid" },
        h("section", { "aria-label": "Judge path" }, h("div", { class: "label" }, "Judge path, 2 minutes"),
          h("ol", { class: "steps" },
            h("li", {}, h("b", {}, "Watch a live decision. "), pick ? link(`/board#receipt=${pick.seq}`, `Open /board with ${pick.rec.k === "reprice" ? "the latest Reprice" : "the latest decision"} selected`) : link("/board", "Open /board (no decision yet)")),
            checkStep,
            h("li", {}, h("b", {}, "Try to trick it. "), link("/board#try", "Give it a planted rule text")))),
        h("section", { "aria-label": "How it decides" }, h("div", { class: "label" }, pick ? `How it decides: record #${pick.seq}` : "How it decides"),
          h("div", { class: "pipe-mini", style: "margin-top:8px" }, pipe.map((c, i) => h("div", { class: c.status },
            h("small", {}, `${i + 1} ${c.tag}`), c.step, c.result ? h("small", {}, `${MARK[c.status]} ${c.result}`) : null))))),
      renderRunPanel({ repoUrl: cfg.REPO_URL }),
      data.errors?.length ? h("p", { class: "small", style: "margin-top:14px" }, `Read problem: ${data.errors[0]}`) : null),
    h("footer", { class: "site" }, h("span", {}, "Built on Hedera"), cfg.REPO_URL ? link(cfg.REPO_URL, "Repo") : h("span", {}, "Repo link not set"),
      h("span", {}, `${live ? "Live" : "PAPER"} data`), h("span", {}, "EXPERIMENTAL · NOT_PROVEN_EDGE")));
}

const app = document.getElementById("app");
const ctl = createController({
  cfg, fetchFn: (u, i) => fetch(u, i),
  render: (data) => { app.replaceChildren(view(data)); document.documentElement.setAttribute("data-ready", "1"); },
});
ctl.refresh();
setInterval(() => ctl.refresh(), 10_000);
setInterval(() => { const c = document.getElementById("clock"); if (c) c.textContent = new Date().toISOString().slice(11, 19); }, 1000);
