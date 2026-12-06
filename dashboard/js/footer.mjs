// The page footer as the design: built on Hedera, repo, the data label, the exact tokens, the rules hash (short, linking to the Proof view), the
// config version, the topic on HashScan (LIVE), a link that explains the board. Every value comes from the config record, the build config or
// the records; one that is missing is left out. No field holds the AI model name or the trading account, so they are not shown.
import { h, link, TOKENS } from "./dom.mjs";
import { hashscanBase } from "./model.mjs";

export function renderFooter({ cfg, run }) {
  const live = cfg.MODE === "LIVE";
  const c = run?.config?.rec ?? null;
  const ph = typeof c?.ph === "string" && /^[0-9a-f]{8,}$/i.test(c.ph) ? c.ph.slice(0, 8) : null;
  const version = Number.isFinite(c?.v) ? c.v : null;
  const net = /testnet/.test(cfg.MIRROR_BASE_URL ?? "") ? "testnet" : "mainnet";
  const items = [
    h("span", {}, "Built on Hedera"),
    cfg.REPO_URL ? link(cfg.REPO_URL, "Repo") : h("span", {}, "Repo link not set"),
    h("span", {}, `${live ? "Live" : "PAPER"} data`),
    h("span", {}, TOKENS),
    ph ? h("span", { "data-foot": "rules-hash" }, "rules hash ", link("#proof", ph, { class: "mono" })) : null,
    version !== null ? h("span", { "data-foot": "version" }, `version ${version}`) : null,
    live && cfg.HCS_TOPIC_ID ? h("span", { "data-foot": "topic" }, `${net} topic `, link(`${hashscanBase(cfg.MIRROR_BASE_URL)}/topic/${cfg.HCS_TOPIC_ID}`, cfg.HCS_TOPIC_ID, { class: "mono" })) : null,
    link("#proves", "how to read the board"),
    h("span", {}, "No edge is proven. This page shows decisions, not profit."),
  ];
  return h("footer", { class: "site" }, ...items.filter(Boolean));
}
