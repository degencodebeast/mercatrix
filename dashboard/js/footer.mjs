// The page footer as the design: built on Hedera, repo, the data label, the exact tokens, the rules hash (short, linking to the Proof view), the
// config version, the topic and the trading account on HashScan (LIVE), a link that explains the board. Every value comes from the config record,
// the build config or the records; one that is missing is left out. The trading account is the nativeId of a LIVE agent id; a PAPER id has none.
// No field holds the AI model name ("no data in the records"), so it is not shown.
import { h, link } from "./dom.mjs";
import { accountOfUaid, networkOfMirror } from "./model.mjs";

export function renderFooter({ cfg, run, status = null, onTour = null }) {
  const live = cfg.MODE === "LIVE";
  const c = run?.config?.rec ?? null;
  const ph = typeof c?.ph === "string" && /^[0-9a-f]{8,}$/i.test(c.ph) ? c.ph.slice(0, 8) : null;
  const version = Number.isFinite(c?.v) ? c.v : null;
  const net = networkOfMirror(cfg.MIRROR_BASE_URL); // "mainnet" only when the mirror URL names it; else no word
  const acct = live ? accountOfUaid(run?.identity?.rec.id ?? status?.uaid ?? null) : null; // the account is in a LIVE agent id's nativeId; a PAPER id has none
  const scan = (network) => `https://hashscan.io/${network}`;
  const items = [
    h("span", {}, "Built on Hedera"),
    cfg.REPO_URL ? link(cfg.REPO_URL, "Repo") : h("span", {}, "Repo link not set"),
    h("span", {}, `${live ? "Live" : "PAPER"} data`),
    ph ? h("span", { "data-foot": "rules-hash" }, "rules hash ", link("#proof", ph, { class: "mono" })) : null,
    version !== null ? h("span", { "data-foot": "version" }, `version ${version}`) : null,
    live && cfg.HCS_TOPIC_ID ? h("span", { "data-foot": "topic" }, `${net ? `${net} ` : ""}topic `, net ? link(`${scan(net)}/topic/${cfg.HCS_TOPIC_ID}`, cfg.HCS_TOPIC_ID, { class: "mono" }) : h("span", { class: "mono" }, cfg.HCS_TOPIC_ID)) : null,
    acct ? h("span", { "data-foot": "account" }, "trading account ", link(`${scan(acct.network)}/account/${acct.account}`, acct.account, { class: "mono" })) : null,
    link("#proves", "how to read the board"),
    onTour ? h("button", { type: "button", class: "btn tour-foot", onclick: () => onTour() }, "Tour") : null, // the board only: the tour lights parts of the board
    h("span", {}, "No edge is proven. This page shows decisions, not profit."),
  ];
  return h("footer", { class: "site" }, ...items.filter(Boolean));
}
