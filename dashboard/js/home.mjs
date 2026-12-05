// Home page at /: one screen. Everything shown is live or links to a real screen.
import { h, link } from "./dom.mjs";
import { loadAll, topicCount } from "./data.mjs";
import { splitRun, hashscanBase, PIPELINE } from "./model.mjs";

const cfg = window.MX_CONFIG;
const live = cfg.MODE === "LIVE";

function pickLatest(run) {
  const reprices = run.decisions.filter((d) => d.rec.k === "reprice");
  return reprices.length ? reprices[reprices.length - 1] : run.decisions[run.decisions.length - 1] ?? null;
}

async function main() {
  let data;
  try { data = await loadAll(cfg); } catch (e) { data = { rows: [], errors: [String(e.message)] }; }
  const run = splitRun(data.rows);
  let count = run.total;
  if (live) { try { count = (await topicCount(cfg)) ?? count; } catch { /* keep records read */ } }
  const hs = hashscanBase(cfg.MIRROR_BASE_URL);
  const pick = pickLatest(run);
  const counter = live && cfg.HCS_TOPIC_ID
    ? link(`${hs}/topic/${cfg.HCS_TOPIC_ID}`, `${count} records on Hedera`)
    : h("span", {}, `${count} records in the local PAPER log (not on Hedera)`);
  let checkStep;
  if (live && pick) {
    const url = pick.rec.tx ? `${hs}/transaction/${encodeURIComponent(pick.rec.tx)}` : `${hs}/topic/${cfg.HCS_TOPIC_ID}/message/${pick.seq}`;
    checkStep = h("li", {}, h("b", {}, "Check it on Hedera. "), link(url, pick.rec.tx ? "The on-chain cancel on HashScan" : `HCS record #${pick.seq} on HashScan`), " and its HCS record.");
  } else {
    checkStep = h("li", {}, h("b", {}, "Check it on Hedera. "), live ? "No decision record yet." : "Not available in PAPER mode: this log is local and not on Hedera.");
  }
  const app = document.getElementById("app");
  app.replaceChildren(h("div", { class: "wrap" },
    h("header", { class: "hdr" }, h("div", { class: "hdr-row" }, h("span", { class: "wordmark" }, "MERCATRIX"),
      h("span", { class: `tag ${live ? "solid" : "dashed"}` }, live ? "LIVE" : "PAPER"), h("span", { class: "tag" }, "EXPERIMENTAL"), h("span", { class: "tag" }, "NOT_PROVEN_EDGE"))),
    h("main", { class: "home" },
      h("h1", {}, "The market maker that reads the rules before it quotes."),
      h("p", { class: "one" }, "Prices Prism markets from deeper venues, quotes or refuses on its own, and records every decision on Hedera."),
      h("div", { class: "cta" }, h("a", { class: "btn", href: "/board" }, "Enter the live board"), h("span", { class: "count", id: "count" }, counter)),
      h("div", { class: "grid" },
        h("section", { "aria-label": "Judge path" }, h("div", { class: "label" }, "Judge path, 2 minutes"),
          h("ol", { class: "steps" },
            h("li", {}, h("b", {}, "Watch a live decision. "), pick ? link(`/board#receipt=${pick.seq}`, `Open /board with ${pick.rec.k === "reprice" ? "the latest Reprice" : "the latest decision"} selected`) : link("/board", "Open /board (no decision yet)")),
            checkStep,
            h("li", {}, h("b", {}, "Try to trick it. "), link("/board#try", "Give it a planted rule text")))),
        h("section", { "aria-label": "How it decides" }, h("div", { class: "label" }, "How it decides"),
          h("div", { class: "pipe-mini", style: "margin-top:8px" }, PIPELINE.map(([n, t], i) => h("div", {}, h("small", {}, `${i + 1} ${t}`), n))))),
      data.errors?.length ? h("p", { class: "small", style: "margin-top:14px" }, `Read problem: ${data.errors[0]}`) : null),
    h("footer", { class: "site" }, h("span", {}, "Built on Hedera"), cfg.REPO_URL ? link(cfg.REPO_URL, "Repo") : h("span", {}, "Repo link not set"))));
  document.documentElement.setAttribute("data-ready", "1");
}
main();
