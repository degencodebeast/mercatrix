// The header, three rows (R3): 1 name, mode badge, quiet tokens, clock and record count, then the role sentence;
// 2 navigation; 3 the status strip. The run id and the full Agent ID are on Proof and identity, not here.
import { h, flap, counterFlap, tokenPills } from "./dom.mjs";
import { pulse, stateReadout, ROLE_SENTENCE, sourceAges, usd2 } from "./model.mjs";

export const NAV = [
  { id: "board", text: "Board", href: "#board" },
  { id: "receipts", text: "Receipts", href: "#receipts" },
  { id: "markets", text: "Markets", href: "#markets" },
  { id: "audit", text: "HCS audit", href: "#audit" },
  { id: "try", text: "Judge try", href: "#try" },
];
export const MORE = [
  { id: "rules", text: "Rule diff", href: "#rules" },
  { id: "policy", text: "Policy", href: "#policy" },
  { id: "proof", text: "Proof and identity", href: "#proof" },
  { id: "verify", text: "Verify this agent", href: "#verify" },
];

export function renderHeader(ctx, view, startedAtMs, nowMs) {
  const { data: d, run } = ctx;
  const status = d.status;
  const live = ctx.cfg.MODE === "LIVE";
  const stale = ctx.stale.stale && status !== null;
  const p = pulse(d.starting ? { state: "starting" } : status, startedAtMs, nowMs);
  const ro = stateReadout(d.starting ? null : status, d.starting, nowMs);
  const asOf = stale ? ` as of ${ctx.stale.asOf ?? "unknown time"}` : "";

  const banner = stale
    ? h("div", { class: "banner loud hdr-banner", role: "alert", id: "stale-banner" }, p.text, ". Every live value below is from the last status and is not current.")
    : null;

  const runId = ctx.run.config?.rec.ri ?? status?.ri ?? null; // the run id (ri) as the records and /status carry it, in its short form; none when neither has it
  const row1 = h("div", { class: "hdr-row r1" },
    h("div", { class: "line" },
      h("a", { class: "wordmark", href: "/" }, "MERCATRIX"),
      h("span", { class: `tag ${live ? "solid" : "dashed"}` }, live ? "LIVE" : "PAPER"),
      tokenPills(),
      h("span", { class: "right small" },
        "UTC ", h("b", { id: "clock", class: "mono" }, new Date(nowMs).toISOString().slice(11, 19)),
        runId ? h("span", { class: "runid" }, " run ", h("span", { class: "mono", "data-run-id": "1" }, runId)) : null,
        h("a", { href: "#audit", class: "count" }, counterFlap(d.count), live ? " records on Hedera" : " records in the PAPER log"))),
    h("p", { class: "role" }, ROLE_SENTENCE));

  const more = h("details", { class: "more", "data-key": "more" }, h("summary", {}, "More"),
    h("div", { class: "more-list" }, MORE.map((n) => h("a", { href: n.href, ...(view === n.id ? { "aria-current": "page" } : {}) }, n.text))));
  const row2 = h("div", { class: "hdr-row r2" },
    h("nav", { class: "nav", "aria-label": "Views" }, NAV.map((n) => h("a", { href: n.href, ...(view === n.id ? { "aria-current": "page" } : {}) }, n.text))),
    more, // outside the nav: the nav scrolls sideways, which would clip the list
    h("a", { class: "btn ghost proves", href: "#proves" }, "What this proves"));

  const facts = status && !d.starting
    ? [["money in use", Number.isFinite(status.capital_used_usd) && Number.isFinite(status.capital_cap_usd) ? `USD ${usd2(status.capital_used_usd)} of ${usd2(status.capital_cap_usd)}` : null],
      ["safety stops", Number.isFinite(status.breaker_trips) ? status.breaker_trips : null], ["open orders", Number.isFinite(status.open_orders) ? status.open_orders : null]].filter(([, v]) => v !== null) // a field the status lacks shows nothing, never "NaN"
    : [];
  const ageS = status && Number.isFinite(Date.parse(status.at)) ? Math.max(0, Math.round((nowMs - Date.parse(status.at)) / 1000)) : null;
  const lastAt = (d.rows ?? []).map((r) => Date.parse(r.rec?.t)).filter(Number.isFinite).reduce((a, b) => Math.max(a, b), -Infinity);
  const lastRecordS = Number.isFinite(lastAt) ? Math.max(0, Math.round((nowMs - lastAt) / 1000)) : null; // the newest record's own time, never made up
  const sources = status && !d.starting ? sourceAges(status, nowMs) : [];
  const loss = status && !d.starting && typeof status.loss_today_usd === "number" && Number.isFinite(status.loss_today_usd) ? status.loss_today_usd : null;
  const spent = status && !d.starting && typeof status.llm_spent_usd === "number" && Number.isFinite(status.llm_spent_usd) ? status.llm_spent_usd : null;
  const llmCap = run.config?.rec.cfg?.llm; // the cap the run started with (config record); no call count is stored, so none is shown
  const llm = spent === null ? null : `AI spend USD ${usd2(spent)}${typeof llmCap === "number" && Number.isFinite(llmCap) ? ` of ${llmCap.toFixed(2)}` : ""}`;
  const row3 = h("div", { class: "hdr-row r3", role: "status", "aria-label": "Trading state" },
    h("div", { class: "state" }, h("span", { class: "label" }, "Trading state"),
      ro.flap ? flap(ro.word, { size: "m", accent: ro.accent, key: "state" }) : h("span", { class: ro.accent ? "accent big" : "big" }, ro.word),
      h("span", { class: ro.flap ? "" : "small" }, ro.line), ro.flap ? h("span", { class: "small" }, `cause: ${ro.cause}`) : null,
      h("span", { class: `pulse${p.kind === "warn" ? " warn" : ""}`, id: "pulse" }, p.text)),
    h("div", { class: `facts${stale ? " stale" : ""}` }, facts.map(([k, v]) => h("span", {}, `${k} `, h("b", {}, String(v)), asOf))),
    h("div", { class: "small ages" }, [ageS === null ? "no status time" : `status ${ageS} s old`, lastRecordS === null ? null : ` · last record ${lastRecordS} s ago`]),
    sources.length || loss !== null || llm !== null ? h("div", { class: "small srcline", "data-srcline": "1" },
      sources.map((s) => h("span", {}, `read ${s.name} ${s.ageS} s ago`)), loss !== null ? h("span", {}, `lost today USD ${usd2(loss)}`) : null, llm !== null ? h("span", {}, llm) : null) : null);

  return h("header", { class: "hdr" }, banner, row1, row2, row3,
    d.errors.length ? h("div", { class: "banner" }, d.errors.map((e) => h("div", {}, `Read problem: ${e}`))) : null,
    d.behind ? h("div", { class: "banner" }, "Catching up on records from the mirror node. The newest may arrive on the next poll.") : null,
    run.config ? null : h("div", { class: "banner" }, "No config record yet. No run is shown."));
}
