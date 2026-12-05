// "Ask the agent" (ticket 19): one question in, one short answer out, with links to the records it used.
// The panel only POSTs {question} to /ask and shows the reply as text. It has no other call and no action.
import { h, link } from "./dom.mjs";
import { hashscanTopicMessage } from "./views_board.mjs";

export const ASK_LABEL = "Answers come from an LLM reading this agent's public records. It cannot trade.";
export const AI_LABEL = "AI summary. Check the linked records.";
const EXAMPLES = ["Why did you hold BTC?", "What is your loss today?"];
const QUESTION_MAX = 300;

let panel = null; // the board redraws on every poll; one panel lives on, so a typed question and an answer stay

export function resetAsk() { panel = null; }

// Each cited record number links to HashScan (LIVE) or to the receipt on this board (PAPER).
export function recordLinks(ctx, seqs) {
  return seqs.map((seq) => link(hashscanTopicMessage(ctx, seq) ?? `#receipt=${seq}`, `#${seq}`, { class: "rec-link" }));
}

function answerBox(ctx, a) {
  if (a.kind === "budget") return h("p", { class: "banner" }, a.answer, " ", link("#audit", "HCS audit page"));
  if (a.kind === "no_record") return h("p", { class: "banner" }, a.answer);
  if (a.kind === "cannot" || a.cannot_answer) return h("p", { class: "banner" }, a.answer);
  const cited = a.cited_seqs ?? [];
  return h("div", { class: "box", style: "margin-top:12px" },
    h("div", { class: "label" }, "Answer"),
    h("p", { style: "font-size:17px;margin:6px 0" }, a.answer),
    h("p", { class: "small" }, "Records used: ", ...cited.flatMap((_, i) => [i ? " " : null, recordLinks(ctx, [cited[i]])[0]])),
    h("p", { class: "small", style: "font-weight:600" }, AI_LABEL));
}

export function renderAsk(ctx, fetchFn = fetch) {
  if (panel) { panel.ctx = ctx; return panel.el; }
  const state = { ctx };
  const out = h("div", { id: "ask-out", "aria-live": "polite" });
  const field = h("input", { id: "ask-q", type: "text", maxlength: String(QUESTION_MAX), placeholder: "Ask about this agent", style: "min-width:min(440px,70vw)", "aria-label": "Your question" });
  const go = h("button", { class: "btn", type: "button" }, "Ask");
  const run = async () => {
    const question = String(field.value ?? "").trim();
    if (!question) return;
    go.disabled = true;
    out.replaceChildren(h("p", { class: "small" }, "Reading the records. This can take a few seconds."));
    try {
      const base = (state.ctx.cfg.API_BASE_URL ?? "").replace(/\/+$/, "");
      const res = await fetchFn(`${base}/ask`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ question }) });
      if (res.status === 429) out.replaceChildren(h("p", { class: "banner" }, `Too many questions. Wait ${res.headers.get("Retry-After") ?? "a few"} seconds.`));
      else if (!res.ok) out.replaceChildren(h("p", { class: "banner" }, `Ask: HTTP ${res.status}`));
      else out.replaceChildren(answerBox(state.ctx, await res.json()));
    } catch (e) {
      out.replaceChildren(h("p", { class: "banner" }, `Could not reach the agent API: ${e.message}`));
    } finally { go.disabled = false; }
  };
  go.addEventListener("click", run);
  field.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
  const examples = EXAMPLES.map((q) => h("button", { class: "btn ghost", type: "button", onclick: () => { field.value = q; } }, q));
  const el = h("section", { class: "sec", "aria-label": "Ask the agent" },
    h("div", { class: "sec-head" }, h("h2", {}, "Ask the agent"), h("span", { class: "small" }, "read-only")),
    h("p", { class: "small" }, ASK_LABEL),
    h("div", { class: "try-row" }, field, go),
    h("div", { class: "try-row" }, examples),
    out);
  panel = { el, get ctx() { return state.ctx; }, set ctx(c) { state.ctx = c; } };
  return el;
}
