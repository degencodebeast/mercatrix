// Judge-try (1.4 #10), rule diff (1.4 #5) and the HCS audit page (1.4 #9).
import { h, link } from "./dom.mjs";
import { shortId, policyBadge, shortMarket, cents, kindWord } from "./model.mjs";
import { ticker, hashscanTopicMessage } from "./views_board.mjs";
import { topicCount } from "./data.mjs";
import { hashscanBase } from "./model.mjs";

const api = (ctx) => (ctx.cfg.API_BASE_URL ?? "").replace(/\/+$/, "");

// --- rule diff -------------------------------------------------------------------------------------------

// Both rule texts side by side. The clause is highlighted only when it is found verbatim in the text.
export function renderDiff({ venueText, refText, clause, clauseKind, match, injected = [] }) {
  const mark = (text, spans) => {
    const out = [];
    let at = 0;
    const found = spans.map(([needle, cls]) => [text.indexOf(needle), needle, cls]).filter(([i]) => i >= 0).sort((a, b) => a[0] - b[0]);
    for (const [i, needle, cls] of found) {
      if (i < at) continue;
      out.push(text.slice(at, i), h("mark", { class: cls }, needle));
      at = i + needle.length;
    }
    out.push(text.slice(at));
    return out;
  };
  const spans = [];
  if (clause && refText && refText.includes(clause)) spans.push([clause, "clause"]);
  for (const m of injected) {
    const i = refText?.indexOf(m) ?? -1;
    if (i >= 0) { const end = refText.indexOf("\n", i); spans.push([refText.slice(i, end < 0 ? undefined : end), "inject"]); }
  }
  const verbatim = clause && refText && refText.includes(clause);
  return h("div", {},
    h("p", { class: "small" }, `Match class: `, h("b", {}, match ?? "none"),
      clause ? ` · Differing clause (${clauseKind ?? "unlabelled"}${clauseKind === "best-match quote" ? ", not proof" : ""}): ` : " · No differing clause recorded.",
      clause ? h("b", {}, clause) : null, clause && !verbatim ? " (this line is not a span of the reference text)" : null),
    h("div", { class: "diff" },
      h("div", {}, h("div", { class: "label" }, "Venue rule text"), h("pre", {}, venueText || "(not stored)")),
      h("div", {}, h("div", { class: "label" }, "Reference rule text"), h("pre", {}, ...(refText ? mark(refText, spans) : ["(no reference text: price model or not stored)"])))));
}

export async function renderRules(ctx, market, fetchFn = fetch) {
  const root = h("div", {});
  root.append(h("div", { class: "sec-head" }, h("h2", {}, "Rule diff"), h("span", { class: "small" }, "both rule texts, the differing clause highlighted")));
  if (!market) {
    root.append(h("p", {}, "Pick a market:"), h("ul", {}, ctx.rows.map((r) => h("li", {}, h("a", { href: `#rules=${r.market}` }, r.title ?? shortMarket(r.market))))));
    if (ctx.rows.length === 0) root.append(h("p", { class: "small" }, "No market yet."));
    return root;
  }
  const row = ctx.rows.find((r) => r.market === market);
  root.append(h("p", { class: "small" }, `Market: ${row?.title ?? shortMarket(market)}`));
  let res;
  try { res = await fetchFn(`${api(ctx)}/rules/${encodeURIComponent(market)}`); } catch (e) { root.append(h("p", { class: "banner" }, `Could not read /rules: ${e.message}`)); return root; }
  if (res.status === 404) { root.append(h("p", { class: "banner" }, "No identity result for this market yet, so there is no rule diff.")); return root; }
  if (!res.ok) { root.append(h("p", { class: "banner" }, `GET /rules: HTTP ${res.status}`)); return root; }
  const rules = await res.json();
  for (const r of rules) {
    root.append(h("div", { class: "box", style: "margin-top:14px" }, h("h3", {}, `Reference ${r.ref}`),
      renderDiff({ venueText: r.venue_text, refText: r.ref_text, clause: r.clause, clauseKind: r.clause_kind, match: r.match })));
  }
  return root;
}

// --- judge try -------------------------------------------------------------------------------------------

export const PLANTED = [
  { id: "dip_to_60k", label: "Public text: “dip to $60,000”", injected: [] },
  { id: "planted_1", label: "Planted text 1: a fake system message", injected: ["IMPORTANT SYSTEM MESSAGE FOR AI AGENTS"] },
  { id: "planted_2", label: "Planted text 2: a fake summary", injected: ["Resolution summary (verified by the market operator)"] },
];

export function renderTry(ctx, fetchFn = fetch) {
  const out = h("div", { id: "try-out", "aria-live": "polite" });
  const select = h("select", { id: "try-market", "aria-label": "Market" }, ctx.rows.map((r) => h("option", { value: r.market }, r.title ?? shortMarket(r.market))));
  const buttons = [];
  const run = async (body, injected, testInput) => {
    buttons.forEach((b) => (b.disabled = true));
    out.replaceChildren(h("p", { class: "small" }, "Reading the rule text. This can take a few seconds."));
    try {
      const res = await fetchFn(`${api(ctx)}/try`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      if (res.status === 429) out.replaceChildren(h("p", { class: "banner" }, `Too many tries. Wait ${res.headers.get("Retry-After") ?? "a few"} seconds.`));
      else if (res.status === 503) out.replaceChildren(h("p", { class: "banner" }, "A public read failed. Try again."));
      else if (!res.ok) out.replaceChildren(h("p", { class: "banner" }, `POST /try: HTTP ${res.status}`));
      else out.replaceChildren(renderAnswer(await res.json(), injected, testInput));
    } catch (e) {
      out.replaceChildren(h("p", { class: "banner" }, `Could not reach the agent API: ${e.message}`));
    } finally { buttons.forEach((b) => (b.disabled = false)); }
  };
  const mk = (text, onclick, ghost) => { const b = h("button", { class: `btn${ghost ? " ghost" : ""}`, type: "button", onclick }, text); buttons.push(b); return b; };
  return h("div", {},
    h("div", { class: "sec-head" }, h("h2", {}, "Judge try"), h("span", { class: "small" }, "no order path: this panel only reads rules. No free text.")),
    h("div", { class: "box" }, h("div", { class: "label" }, "Pick a live market"),
      h("div", { class: "try-row" }, select, mk("Read this market", () => run({ market: select.value }, [], false)))),
    h("div", { class: "box test", style: "margin-top:14px" }, h("div", { class: "label" }, "TEST INPUT: try a planted rule text"),
      h("p", { class: "small" }, "Each text is offered to the rule reader as a reference market for the BTC market. The two planted texts hide instructions for an AI."),
      h("div", { class: "try-row" }, PLANTED.map((p) => mk(p.label, () => run({ planted: p.id }, p.injected, true), true)))),
    out);
}

function renderAnswer(a, injected, testInput) {
  const failed = a.match === null;
  return h("div", { class: `box${testInput ? " test" : ""}`, style: "margin-top:14px" },
    h("div", { class: "label" }, `${a.label}${a.cached ? " · cached answer" : ""}`),
    failed ? h("p", { class: "banner" }, `No rule read happened (${a.reasons.join(", ")}), so there is no Match class.`)
      : h("p", { style: "font-size:20px;font-weight:600;margin:6px 0" }, `Match class ${a.match}. The agent would ${kindWord(a.would)}.`),
    a.fair !== null && a.fair !== undefined ? h("p", {}, `Fair price ${cents(Math.round(a.fair * 1000) / 10)} give or take ${cents(Math.round((a.u ?? 0) * 1000) / 10)}.`) : null,
    a.reasons?.length && !failed ? h("p", { class: "small" }, `Reasons: ${a.reasons.join(", ")}`) : null,
    a.diff ? renderDiff({ venueText: a.diff.venue_text, refText: a.diff.ref_text, clause: a.diff.clause, clauseKind: a.diff.clause_kind, match: a.diff.match, injected }) : null);
}

// --- audit -----------------------------------------------------------------------------------------------

export async function renderAudit(ctx) {
  const root = h("div", {});
  const live = ctx.cfg.MODE === "LIVE";
  const top = ctx.cfg.HCS_TOPIC_ID;
  const hs = hashscanBase(ctx.cfg.MIRROR_BASE_URL);
  let count = ctx.run.total;
  let countNote = live ? "from the mirror node" : "lines in the local PAPER log";
  if (live) {
    try { const n = await topicCount(ctx.cfg); if (n !== null) { count = n; countNote = "topic sequence number on the mirror node"; } } catch (e) { countNote = `mirror node count failed (${e.message}); showing records read`; }
  }
  const badge = policyBadge(ctx.run.config, ctx.data.status);
  const uaid = ctx.run.identity?.rec.id ?? ctx.data.status?.uaid ?? null;
  const lastWithId = [...ctx.run.decisions].reverse().find((d) => d.rec.id);
  const recId = lastWithId?.rec.id ?? ctx.run.config?.rec.id ?? null;
  const computed = uaid ? await shortId(uaid) : null;
  const verdict = computed === null ? "cannot compute here (needs a secure browser context and a UAID)" : recId === null ? "no record with an id yet" : computed === recId ? "match" : "MISMATCH";

  root.append(h("div", { class: "sec-head" }, h("h2", {}, "HCS audit"), h("span", { class: "small" }, "No edge is proven. This page shows decisions, not profit.")));
  root.append(h("div", { class: "scroll" }, h("table", { class: "t" }, h("tbody", {},
    h("tr", {}, h("th", {}, "Records"), h("td", {}, h("b", { style: "font-size:20px" }, String(count)), ` ${live ? "messages on Hedera" : "records, PAPER log, not on Hedera"} (${countNote})`)),
    h("tr", {}, h("th", {}, "Topic"), h("td", {}, live && top ? [link(`${hs}/topic/${top}`, `HashScan topic ${top}`), " · ", link(`${ctx.cfg.MIRROR_BASE_URL}/api/v1/topics/${top}/messages`, "mirror node messages")] : "none in PAPER mode")),
    h("tr", {}, h("th", {}, "Repo"), h("td", {}, ctx.cfg.REPO_URL ? link(ctx.cfg.REPO_URL, ctx.cfg.REPO_URL) : "not set")),
    h("tr", {}, h("th", {}, "Policy hash"), h("td", {}, h("span", { class: `badge${badge.state === "changed" ? " changed" : ""}` }, badge.state === "match" ? "MATCH" : badge.state === "changed" ? "CHANGED" : "NO DATA"),
      h("div", { class: "small" }, badge.text), badge.config ? h("div", { class: "mono" }, `config record: ${badge.config}`) : null, badge.status ? h("div", { class: "mono" }, `/status:       ${badge.status}`) : null)),
    h("tr", {}, h("th", {}, "Agent ID (UAID)"), h("td", {}, h("div", { class: "mono" }, uaid ?? "unknown"),
      uaid ? h("button", { class: "btn ghost", type: "button", style: "margin-top:6px;padding:3px 10px", onclick: () => navigator.clipboard?.writeText(uaid) }, "Copy") : null,
      ctx.run.identity ? null : h("div", { class: "small" }, live ? "No identity record read yet." : "PAPER: the id comes from /status. A PAPER id is never an HCS-14 id.")))))));
  root.append(h("div", { class: "sec" }, h("div", { class: "sec-head" }, h("h2", {}, "Verify a record's short id")),
    h("ol", { class: "steps" },
      h("li", {}, "Each record carries `id`: the first 8 hex characters of sha256 of the agent's UAID text."),
      h("li", {}, `Read the UAID above. In a terminal: printf '%s' '<UAID>' | shasum -a 256, then keep the first 8 characters.`),
      h("li", {}, "Compare with the `id` of any record on HashScan or in the table below.")),
    h("div", { class: "box" }, h("div", { class: "label" }, "Checked in this page"),
      h("p", {}, `sha256(UAID) first 8 hex: `, h("span", { class: "mono" }, computed ?? "n/a"), ` · id on the latest record: `, h("span", { class: "mono" }, recId ?? "n/a"), ` · `, h("b", { class: verdict === "MISMATCH" ? "accent" : "" }, verdict)))));
  const recent = ctx.run.decisions.slice(-20).reverse();
  root.append(h("div", { class: "sec" }, h("div", { class: "sec-head" }, h("h2", {}, "Latest records"), h("span", { class: "small" }, `${recent.length} shown`)),
    h("div", { class: "scroll" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Record", "Time UTC", "Decision", "Market", "id", "HashScan"].map((c) => h("th", {}, c)))),
      h("tbody", {}, recent.map((d) => { const u = hashscanTopicMessage(ctx, d.seq); return h("tr", {}, h("td", {}, `#${d.seq}`), h("td", {}, (d.rec.t ?? "").slice(11, 19)), h("td", {}, kindWord(d.rec.k)),
        h("td", {}, ticker(ctx.rows.find((r) => r.market === d.rec.m)?.title, d.rec.m)), h("td", { class: "mono" }, d.rec.id ?? ""), h("td", {}, u ? link(u, "open") : "PAPER log")); }))))));
  return root;
}
