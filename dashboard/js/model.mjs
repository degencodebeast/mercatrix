// Pure view logic: records and /status in, plain facts out. No DOM, no network. Every string a venue or an LLM wrote
// stays data here; the views set it with textContent only.

export const DECISION_KINDS = new Set(["quote", "reprice", "hold", "refuse", "pull", "take"]);
export const ACCENT_KINDS = new Set(["refuse", "pull"]); // v3: a Hold held by a check is neutral, not accent
export const NEUTRAL_KINDS = new Set(["hold"]);
export const STARTING_WARN_MS = 5 * 60 * 1000; // F-06-3 [I]: five minutes of "starting" is a warning

export const ROLE_SENTENCE =
  "Mercatrix reads the rules of each new market the first time it sees them, and reviews its first quote on each market before it acts. The AI can stop an order; it can never start or enlarge one.";

// Live USD for display: rounded to 2 decimals, so a float sum such as 0.1 + 0.2 reads "0.30", never "0.30000000000000004".
export const usd2 = (v) => Number(v).toFixed(2);
// The venue's price band, in cents: Prism accepts orders only from TICK_BAND[0] to TICK_BAND[1]. The agent states it in its outside_tick_band records
// (strategy.py BAND_LO and BAND_HI); a test keeps this constant equal to them. Used by the ladder's shaded zone only.
export const TICK_BAND = [5, 95];
export const cents = (x) => (x === null || x === undefined ? "none" : `${+Number(x).toFixed(1)}c`);
export const microsToCents = (m) => (m === null || m === undefined ? null : Math.round(m / 100) / 100);
export const probToCents = (p) => (p === null || p === undefined ? null : Math.round(p * 1000) / 10);
export const shortMarket = (id) => String(id).slice(-8);

// --- records ---------------------------------------------------------------------------------------------

// rows: [{seq, rec, consensus?}] in log order. The run is the latest `config` record; rows join on `ri` only (R112).
export function splitRun(rows) {
  const configs = rows.filter((r) => r.rec.k === "config");
  const config = configs.length ? configs[configs.length - 1] : null;
  const identity = [...rows].reverse().find((r) => r.rec.k === "identity") ?? null;
  const inRun = config ? rows.filter((r) => r.rec.ri === config.rec.ri) : [];
  return {
    config,
    identity,
    decisions: inRun.filter((r) => DECISION_KINDS.has(r.rec.k)),
    states: inRun.filter((r) => r.rec.k === "state"),
    total: rows.length,
  };
}

export function policyBadge(config, status) {
  const full = config?.rec?.ph;
  const live = status?.policy_hash;
  if (!full || !live) return { state: "unknown", text: "policy hash: no data to compare" };
  if (full === live) return { state: "match", text: "policy hash matches", config: full, status: live };
  return { state: "changed", text: "policy hash CHANGED since the config record", config: full, status: live };
}

// R48: the short `id` on a record = first 8 hex of sha256(UAID text). The UAID comes from the `identity` record.
export async function shortId(uaid, subtle = globalThis.crypto?.subtle) {
  if (!subtle) return null;
  const buf = await subtle.digest("SHA-256", new TextEncoder().encode(uaid));
  return [...new Uint8Array(buf)].slice(0, 4).map((b) => b.toString(16).padStart(2, "0")).join("");
}

// A cut preview ends with "..." (R130, Q-09-4): never shown as the whole rule.
export function clausePreview(cl) {
  if (typeof cl !== "string" || cl === "") return null;
  return cl.endsWith("...") ? { text: cl.slice(0, -3), cut: true } : { text: cl, cut: false };
}

// --- plain words -----------------------------------------------------------------------------------------

const KIND_WORD = { quote: "QUOTE", reprice: "REPRICE", hold: "HOLD", refuse: "REFUSE", pull: "PULL", take: "TAKE" };
export const kindWord = (k) => KIND_WORD[k] ?? String(k).toUpperCase();

// The cause tags the agent writes (CauseTag in src/mercatrix/domain.py) in plain words. A test reads that list, so a new tag fails until it has a word.
export const CAUSE_WORDS = {
  operator_stop: "the operator stopped trading", stop_endpoint: "trading was stopped from the stop endpoint", session_loss: "the loss limit for this session was reached",
  daily_loss: "the daily loss limit was reached", stale_reference: "a price source went stale", reconcile_mismatch: "our records and Prism's did not agree",
  inventory_limit: "the most we may hold was reached", breaker_escalation: "the safety breaker tripped too many times", preflight_fail: "a check before start-up failed",
  balance_mismatch: "our balance did not match Prism's", unknown_submit: "the result of an order was not known", shutdown: "the agent was shut down",
  rearm: "the operator started trading again", store_missing: "the saved state was missing", take_rested: "an order we took was left resting",
  leave_orders: "the agent exited and left its orders resting", resting_after_cancel_all: "orders were still resting after a cancel of all", cancel_not_working: "a cancel did not take",
  hcs_config_failed: "the Hedera log could not be set up", orders_left_at_exit: "orders were left resting when the agent exited",
  startup_read_failed: "the agent could not read Prism at start-up", region_blocked: "Prism is not available in this region", venue_refused: "Prism refused us with HTTP 403 or 429",
};
export const causeWord = (tag) => (tag === undefined || tag === null ? "none" : CAUSE_WORDS[tag] ?? String(tag));

// When Prism closes a market, from the resolution date its own title names ("... on December 16, 2026 at 18:00:00 UTC"): "Dec 16, 18:00 UTC". null when the
// title has no full date and time; nothing is guessed.
const CLOSE_MONTHS = { january: "Jan", february: "Feb", march: "Mar", april: "Apr", may: "May", june: "Jun", july: "Jul", august: "Aug", september: "Sep", october: "Oct", november: "Nov", december: "Dec" };
export function closeOf(title) {
  const m = /\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), \d{4} at (\d{1,2}:\d{2})(?::\d{2})? UTC/i.exec(String(title ?? ""));
  return m ? `${CLOSE_MONTHS[m[1].toLowerCase()]} ${Number(m[2])}, ${m[3].padStart(5, "0")} UTC` : null;
}

// A reference id in plain words: "price_model:SAUCE:SAUCE-USD@2026-12-16T18:00Z" reads "SAUCE price model". Text layer only: the record and the mirror keep the id.
// The scheduled event a record's text starts with (ticket 20: `event "test event" +5.0c; ...`) reads "Scheduled event (test): spread +5.0c".
export const plainRefs = (text) => String(text ?? "").replace(/price_model:([A-Za-z0-9._-]+):[^\s,;()]*/g, "$1 price model")
  .replace(/event "([^"]*?)(?: event)?" \+([\d.]+c)/g, "Scheduled event ($1): spread +$2");
export const eventClause = (rec) => { const m = /event "([^"]*?)(?: event)?" \+([\d.]+c)/.exec(String(rec?.why ?? "")); return m ? `Scheduled event (${m[1]}): spread +${m[2]}` : null; };
// The reasons of an AI read that did not happen, in plain words (the codes keep their names in the records).
const REASON_WORDS = { no_llm_key: "no AI key", llm_cap: "the AI spending limit was reached", llm_fail: "the AI call failed" };
export const reasonWord = (code) => REASON_WORDS[code] ?? String(code);

// The stale sources of a still_stale / stale_reference record's own text ("still stale: price_model:SAUCE:SAUCE-USD@... (no quote), deribit:BTC (local time)"),
// as a plain subject: "The SAUCE price model and Deribit". null when the text names none.
const STALE_VENUE_NAMES = { deribit: "Deribit", polymarket: "Polymarket", kalshi: "Kalshi", chainlink: "Chainlink", saucerswap: "SaucerSwap" };
function staleSubject(why) {
  const body = String(why ?? "").replace(/^(?:still stale|stale reference):\s*/, "").replace(/;.*$/, "");
  const names = [];
  for (const part of body.split(/,\s*(?![^()]*\))/)) {
    const m = /^\s*([a-z_]+):([^\s(]+)/i.exec(part);
    if (!m) continue;
    const name = m[1] === "price_model" ? `${m[2].split(":")[0]} price model` : STALE_VENUE_NAMES[m[1]] ?? m[1][0].toUpperCase() + m[1].slice(1);
    if (!names.includes(name)) names.push(name);
  }
  if (!names.length) return null;
  const withThe = names.map((n) => (/price model$/.test(n) ? `the ${n}` : n));
  const text = withThe.length > 1 ? `${withThe.slice(0, -1).join(", ")} and ${withThe[withThe.length - 1]}` : withThe[0];
  return { text: text[0].toUpperCase() + text.slice(1), many: names.length > 1 };
}
const staleReason = (rec, ending) => { const s = staleSubject(rec.why); return s ? `${s.text} ${s.many ? "have" : "has"} no fresh price, so we ${ending}.` : `A price source has no fresh price, so we ${ending}.`; };

// Hold and Refuse codes in plain words (1.4 #11). `rec` adds the numbers the record carries.
export function plainReason(rec) {
  const code = rec.code ?? "";
  const gap = rec.sxg !== undefined ? ` Size times gap: USD ${rec.sxg}.` : "";
  const table = {
    venue_seed: `A resting order from the venue's own seed account sits far from our fair price. We never take a seed order.${gap}`,
    would_cross: "Our price would cross an order that already rests on the venue. We hold it back and send no order.",
    outside_tick_band: "Fair price is outside the 5c to 95c band the venue allows, so that side gets no order.",
    no_fair_price: "No usable reference gives a fair price right now, so we send no quote.",
    no_usable_reference: "No reference market settles on the same event, so we cannot price this market.",
    take_path_off: `A stale order exists, but the Take path is switched off in this build.${gap}`,
    check_mapping: `The rules of the venue market and its reference may have changed. We re-check them before we act.${gap}`,
    bad_tick: "The price is not on the venue's price grid, so we do not send it.",
    resume_wait: "A side was cancelled lately. We wait three clean ticks before we quote it again.",
    fed_side_unproven: "The side of the Fed market is not proven yet, so we do not trade it.",
    resting: "Our quote still rests at the right price. Nothing to change.",
    halted: "The agent is halted, so it quotes nothing and sends no order.",
    repricing: "A reprice is in progress. We wait for it to end.",
    cancel_pending: "A cancel is in progress. We wait for it to end.",
    live_order_cancel: "A live order had no legal price any more, so we cancelled it.",
    veto_hold: "The AI review stopped this order. The review can stop an order; it never starts one.",
    first_seen: "We saw this order for the first time. We cannot prove it is stale yet.",
    not_proven: "We could not prove the order is stale, so we do not take it.",
  };
  if (code === "still_stale") return staleReason(rec, "do not quote");
  if (code === "stale_reference") return staleReason(rec, "pulled our orders");
  return table[code] ?? null;
}

// One headline per decision. R134: a Refuse or Hold that carries cancels is ONE line ("Refuse, cancelled bid 28c").
export function headline(rec) {
  const word = kindWord(rec.k);
  const nice = `${word[0]}${word.slice(1).toLowerCase()}`;
  const cancel = /(?:^|\s)(cancelled [^;]*)/.exec(String(rec.why ?? ""));
  if (cancel && (rec.rph === "cancel" || String(rec.why).startsWith("cancelled "))) return `${nice}, ${cancel[1]}`;
  if (rec.k === "reprice") return `Reprice (${rec.rph === "cancel" ? "cancel step" : "place step"})`;
  return nice;
}

// What the record did at the venue: "cancel" (a cancel phase, any kind), "place" (a signed order), or "none".
// `line` is the "Our order" text; `step` is pipeline step 6. Both come from here so they cannot disagree.
export function orderAction(rec) {
  const why = String(rec.why ?? "");
  const named = /(?:^|\s)cancelled ([^;]*)/.exec(why);
  if (rec.rph === "cancel" || why.startsWith("cancelled ")) {
    const sides = ["bid", "ask"].filter((x) => named && new RegExp(`\\b${x}\\b`).test(named[1]));
    const text = sides.join(" and ");
    return { kind: "cancel", line: text ? `no new order (cancelled ${text})` : "no new order (cancelled)", step: text ? `cancel ${text}, off-chain` : "cancel, off-chain" };
  }
  const priced = rec.b !== undefined || rec.a !== undefined;
  if ((rec.k === "quote" || rec.k === "reprice") && priced) return { kind: "place", line: sidesText(rec), step: "signed order, off-chain" };
  if (rec.k === "take" && rec.tk) return { kind: "place", line: `take at ${cents(rec.tk.p)}`, step: "signed order, off-chain" };
  return { kind: "none", line: "no order", step: "no order" };
}

function sidesText(rec) {
  const bid = rec.b !== undefined ? `bid ${cents(rec.b)}` : null;
  const ask = rec.a !== undefined ? `ask ${cents(rec.a)}` : null;
  return [bid, ask].filter(Boolean).join(", ") || "no order";
}

// The plain "why" sentence, built by code from the record fields (1.4 #4). The record's own `why` follows as detail.
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

// The newest decision of the same market before `seq`, or null. Used to say how a reprice moved.
export const hasPrices = (d) => isNum(d.rec.b) || isNum(d.rec.a);
export function previousDecision(decisions, seq, market, keep = () => true) {
  let best = null;
  for (const d of decisions) if (d.rec.m === market && d.seq < seq && keep(d) && (best === null || d.seq > best.seq)) best = d;
  return best;
}

// A reprice told from two records: how the fair price moved and what we did to each side. Only numbers both records carry.
// null when nothing can be said (no previous record, nothing moved).
function repriceStory(rec, prev) {
  if (!prev) return null;
  const moves = [];
  for (const [key, word] of [["b", "bid"], ["a", "ask"]]) {
    if (isNum(rec[key]) && isNum(prev[key]) && rec[key] !== prev[key]) moves.push({ word, up: rec[key] > prev[key], from: prev[key], to: rec[key] });
  }
  if (!moves.length) return null;
  const verb = (m) => (m.up ? "raised" : "lowered");
  const clauses = moves.map((m, i) => `${i > 0 && verb(m) === verb(moves[0]) ? "" : `${verb(m)} `}our ${m.word} from ${cents(m.from)} to ${cents(m.to)}`);
  const acts = clauses.join(" and ");
  const fairMoved = isNum(rec.f) && isNum(prev.f) && rec.f !== prev.f;
  let out = fairMoved
    ? `The fair price ${rec.f > prev.f ? "rose" : "fell"} from ${cents(prev.f)} to ${cents(rec.f)}, so we ${acts}.`
    : `We ${acts}.`;
  const missing = [["b", "bid"], ["a", "ask"]].filter(([k]) => !isNum(rec[k])).map(([, w]) => w);
  if (missing.length === 1) out += ` We did not place the ${missing[0]}.${plainReason(rec) ? ` ${plainReason(rec)}` : ""}`;
  return out;
}

// One plain Hedge line, only from a Hedge clause the record itself stores in `why` (the strategy writes it for HBAR and SAUCE). Never made up.
export function hedgeLine(rec) {
  const why = String(rec?.why ?? "");
  const small = /Hedge: skipped, below minimum \(USD (\d+(?:\.\d+)?)\)/.exec(why);
  if (small) return `No offsetting trade: the amount is under USD ${small[1]}.`;
  if (/Hedge: skipped, no hedge venue/.test(why)) return "No offsetting trade: no market to trade it on.";
  return null;
}

// `raw: false` (the list tables) leaves the record's own text out of the sentence: the list shows it behind its "record text" disclosure instead.
// A short line for the selected decision, from the market's own title (no short-title field exists in the status or the config): a leading "Will", the
// trailing "?" and a ", <year>" or time-of-day tail are dropped, "$" amounts read "USD". "Will HBAR be at or above $0.05 on December 16, 2026?" gives
// "HBAR at or above USD 0.05 on December 16". null when there is no title.
export function shortLine(title) {
  if (!title) return null;
  let t = String(title).trim().replace(/\?$/, "").replace(/^Will\s+/i, "").replace(/\s+(be|is)\s+/i, " ")
    .replace(/(?<=\b\d{1,2}),\s*\d{4}(,?\s+at\s+\d{1,2}:\d{2}(:\d{2})?\s*UTC)?$/, "") // only the date tail "<day>, <year>" or "<day>, <year> at HH:MM UTC" at the very end; any other number (a price, "by 2030", "November 2026") and any later condition keep the title
    .replace(/\$(\d)/g, "USD $1");
  return t.length ? t : String(title);
}

export function whySentence(rec, title, prev = null, opts = {}) {
  const base = whyBase(rec, title, prev, opts), ev = eventClause(rec);
  return ev && !base.includes("Scheduled event (") ? `${base} ${ev}.` : base; // a quote the agent widened for a scheduled event says so, in plain words
}
function whyBase(rec, title, prev = null, { raw = true } = {}) {
  const name = title ? `\u201c${title}\u201d` : `market ${shortMarket(rec.m ?? "")}`;
  const fair = rec.f !== undefined ? `fair ${cents(rec.f)} give or take ${cents(rec.u)}` : "no fair price";
  switch (rec.k) {
    case "quote":
      return `We quoted ${name}: ${sidesText(rec)}. ${fair[0].toUpperCase()}${fair.slice(1)}.`;
    case "reprice":
      if (orderAction(rec).kind === "cancel") return `We cancelled our quote on ${name} to move it. ${fair[0].toUpperCase()}${fair.slice(1)}.`;
      { const story = repriceStory(rec, prev); if (story) return story; }
      return `We moved our quote on ${name}: ${sidesText(rec)}. ${fair[0].toUpperCase()}${fair.slice(1)}.`;
    case "take":
      return `We took a stale order on ${name} at ${cents(rec.tk?.p)}. Fair was ${cents(rec.f)}.`;
    case "pull":
      return `We pulled our orders on ${name}. ${plainReason(rec) ?? (raw ? plainRefs(rec.why) : "")}`.trim();
    case "refuse":
      return `We refused to quote ${name}: its rules do not settle on the same event (${rec.mc ?? "no class"}).`;
    default:
      return `We held on ${name}. ${plainReason(rec) ?? (raw ? plainRefs(rec.why) : "")}`.trim();
  }
}

// One sentence about one record, from its own fields and the previous priced record of the market (event card).
// `name` is the market's short name. Returns { text, tx }; `tx` is the cancel/order transaction to link, if the record has one.
export function eventLine(rec, name, prev = null) {
  const parts = [kindWord(rec.k), name];
  const act = orderAction(rec);
  if (rec.k === "hold") { if (rec.code) parts.push(rec.code); }
  else if (rec.k === "refuse") { if (rec.mc ?? rec.code) parts.push(rec.mc ?? rec.code); }
  else {
    for (const [key, word] of [["b", "bid"], ["a", "ask"]]) {
      if (!isNum(rec[key])) continue;
      if (prev && isNum(prev[key])) { if (prev[key] !== rec[key]) parts.push(`${word} ${cents(prev[key])} \u2192 ${cents(rec[key])}`); }
      else parts.push(`${word} ${cents(rec[key])}`);
    }
    if (isNum(rec.f)) {
      if (prev && isNum(prev.f)) { if (prev.f !== rec.f) parts.push(`fair ${cents(prev.f)} \u2192 ${cents(rec.f)}`); }
      else parts.push(`fair ${cents(rec.f)}`);
    }
    if (act.kind === "cancel") parts.push(rec.tx ? "cancel on-chain" : act.step);
    else if (act.kind === "place") {
      const sides = [isNum(rec.b) ? "bid" : null, isNum(rec.a) ? "ask" : null].filter(Boolean).join(" and ") || "order";
      parts.push(`new ${sides} signed off-chain`);
    } else if (rec.k === "pull" && rec.tx) parts.push("cancel on-chain");
  }
  return { text: parts.join(" \u00b7 "), tx: rec.tx ?? null };
}

// The timed proof line of a decision: only facts the record carries. `rec.t` is the decision time; the HCS step gets
// "+N s" only when the mirror node gave a consensus time (LIVE). No field gives order latency, so none is shown.
export function proofSteps(rec, seq, consensus, mode = "PAPER") {
  const steps = [{ text: `decided ${String(rec.t ?? "").slice(11, 19)} UTC` }];
  const act = orderAction(rec);
  if (act.kind === "cancel") steps.push(rec.tx ? { text: "cancel on-chain", tx: rec.tx } : { text: act.step });
  else if (act.kind === "place") {
    const sides = [rec.b !== undefined ? "bid" : null, rec.a !== undefined ? "ask" : null].filter(Boolean).join(" and ") || "order";
    steps.push({ text: `new ${sides} signed off-chain` });
    if (rec.tx) steps.push({ text: "on-chain transaction", tx: rec.tx });
  }
  const sent = Date.parse(rec.t ?? "");
  const at = consensus ? Number(consensus) * 1000 : NaN;
  const delta = Number.isFinite(sent) && Number.isFinite(at) ? Math.round((at - sent) / 1000) : null;
  steps.push({ text: `${mode === "LIVE" ? "Hedera log (HCS)" : "PAPER log"} #${seq}${delta !== null && delta >= 0 ? ` +${delta} s` : ""}`, hcs: true });
  return steps;
}

// --- pipeline (1.4 #3) -----------------------------------------------------------------------------------

export const PIPELINE = [
  ["Read the rules", "AI"],
  ["Same event?", "code"],
  ["Fair price", "code"],
  ["Safety check", "code"],
  ["AI check", "AI"],
  ["Order", "code"],
  ["Record on Hedera", "code"],
];
const STOP_STEP = {
  check_mapping: 1, no_usable_reference: 1,
  no_fair_price: 2, venue_seed: 2, take_path_off: 2, not_proven: 2, first_seen: 2, fed_side_unproven: 2,
  would_cross: 3, outside_tick_band: 3, bad_tick: 3, resume_wait: 3, live_order_cancel: 3,
  veto_hold: 4,
};
const NO_READ = new Set(["no_llm_key", "llm_cap", "llm_fail"]);

// status: passed | skipped | held | tripped | stopped | notreached
// `mode` names step 7: a PAPER run writes a local log, never Hedera; a LIVE run writes the Hedera log (HCS).
export function pipelineFor(rec, seq, mode = "PAPER") {
  const code = rec.code ?? "";
  const acting = rec.k === "quote" || rec.k === "reprice" || rec.k === "take";
  let stop = null; // [index, status]
  if (rec.k === "refuse") stop = [1, "stopped"];
  else if (rec.k === "pull") stop = [3, "tripped"];
  else if (rec.rv?.v === "hold" || code === "veto_hold") stop = [4, "held"];
  else if (rec.k === "hold" && code in STOP_STEP) stop = [STOP_STEP[code], "held"]; // a hold with another code (resting, repricing, cancel_pending, still_stale) stops no check
  const reviewed = rec.rv !== undefined;
  const act = orderAction(rec);
  const out = PIPELINE.map(([step, tag], i) => {
    const cell = { step, tag, status: "passed", result: "" };
    if (stop && i > stop[0] && i < 6) cell.status = "notreached";
    if (stop && i === stop[0]) cell.status = stop[1];
    switch (i) {
      case 0:
        cell.result = NO_READ.has(rec.rv?.c) ? "not read" : "read";
        if (NO_READ.has(rec.rv?.c)) cell.status = "skipped";
        break;
      case 1: cell.result = rec.mc ?? "none"; break;
      case 2: cell.result = rec.f !== undefined ? `${cents(rec.f)} ± ${cents(rec.u)}` : "none"; break;
      case 3: cell.result = cell.status === "passed" ? "passed" : cell.status === "tripped" ? "tripped" : cell.status === "held" ? "held" : "-"; break;
      case 4:
        if (reviewed) cell.result = rec.rv.v === "hold" ? "held" : "proceed";
        else { cell.result = `not needed (${rec.k})`; if (cell.status === "passed") cell.status = "skipped"; }
        break;
      case 5:
        if (act.kind === "cancel") { cell.result = act.step; cell.status = "passed"; }
        else if (acting && act.kind === "place" && cell.status === "passed") cell.result = rec.tx ? "on-chain" : act.step;
        else { cell.result = "no order"; if (cell.status === "passed") cell.status = "skipped"; }
        break;
      case 6:
        if (mode !== "LIVE") cell.step = "Record";
        cell.result = seq !== undefined ? `${mode === "LIVE" ? "Hedera log (HCS)" : "PAPER log"} #${seq}` : "logged";
        break;
      default: break;
    }
    if (i === 6) cell.status = "passed";
    return cell;
  });
  return out;
}

// --- markets and /status ---------------------------------------------------------------------------------

// The bare payload before the agent's first tick is {"state": "starting"}. A real status has `trading_state`.
export function isStarting(status) {
  return status !== null && typeof status === "object" && status.state === "starting" && status.trading_state === undefined;
}

export const STATUS_STALE_MS = 30_000; // 3 ticks at the default 10 s tick [I]
const FUTURE_SKEW_MS = 5_000;
const hhmm = (ms) => new Date(ms).toISOString().slice(11, 16);

// M1 (R76): is this /status too old to show as live? A missing, unparsable or future `at` counts as stale.
export function staleness(status, nowMs) {
  const at = typeof status?.at === "string" ? Date.parse(status.at) : NaN;
  if (!Number.isFinite(at)) return { stale: true, asOfMs: null, asOf: null, reason: "no valid time in /status" };
  if (at - nowMs > FUTURE_SKEW_MS) return { stale: true, asOfMs: at, asOf: hhmm(at), reason: "status time is in the future" };
  if (nowMs - at >= STATUS_STALE_MS) return { stale: true, asOfMs: at, asOf: hhmm(at), reason: "status is older than 30 s" };
  return { stale: false, asOfMs: at, asOf: hhmm(at), reason: "" };
}

// --- reference names ----------------------------------------------------------------------------------------
export const VENUE_NAMES = { polymarket: "Polymarket", kalshi: "Kalshi", deribit: "Deribit", chainlink: "Chainlink", prism: "Prism" };
// "Polymarket|will-bitcoin-dip-to-60k-in-december-2026|" -> "Polymarket: Will bitcoin dip to 60k in december 2026".
// The key is venue|id (older records: venue:hash). A lower-case slug reads as words; an instrument name stays as it is.
export function refHeading(ref) {
  const [venueRaw = "", idRaw = ""] = String(ref).split(/[|:]/);
  const v = venueRaw.toLowerCase().replace(/_s$/, "");
  const venue = VENUE_NAMES[v] ?? (v ? v[0].toUpperCase() + v.slice(1) : "Reference");
  const id = idRaw.split("@")[0];
  const name = /^[a-z0-9]+(?:-[a-z0-9]+)+$/.test(id) ? id.replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase()) : id;
  return name && !/^[0-9a-f]{8,}$/.test(name) ? `${venue}: ${name}` : venue;
}

// Price sources of /status.source_ages_s (venue key -> seconds since the agent's last good read, at the status time).
const SOURCE_NAMES = { deribit: "Deribit", polymarket: "Polymarket", kalshi: "Kalshi", "price_model:HBAR": "Chainlink (HBAR)", "price_model:SAUCE": "SaucerSwap (SAUCE)" };
// OUR read age of each source, kept growing since the status time so it stays true between polls. Bad values are left out.
export function sourceAges(status, nowMs) {
  const ages = status?.source_ages_s;
  if (!ages || typeof ages !== "object") return [];
  const at = typeof status.at === "string" ? Date.parse(status.at) : NaN;
  const since = Number.isFinite(at) ? Math.max(0, (nowMs - at) / 1000) : 0;
  return Object.entries(ages)
    .filter(([, s]) => typeof s === "number" && Number.isFinite(s) && s >= 0)
    .map(([k, s]) => ({ name: SOURCE_NAMES[k] ?? k, ageS: Math.round(s + since) }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

// What the header says about the agent's pulse. `startedAt` is the config record time, else when this page first
// saw "starting". After STARTING_WARN_MS without a first tick: a warning, so an agent that never ticks is visible.
export function pulse(status, startedAtMs, nowMs) {
  if (status === null) return { kind: "nodata", text: "no status from the agent yet" };
  if (isStarting(status)) {
    const since = hhmm(startedAtMs);
    const late = nowMs - startedAtMs >= STARTING_WARN_MS;
    return late
      ? { kind: "warn", text: `agent not ticking: starting since ${since} UTC and no first tick`, since }
      : { kind: "starting", text: `starting since ${since} UTC`, since };
  }
  const st = staleness(status, nowMs);
  if (st.stale) {
    return { kind: "warn", text: st.asOf ? `Agent not ticking since ${st.asOf} UTC` : "Agent not ticking: /status has no valid time", since: st.asOf };
  }
  return { kind: "ok", text: "agent ticking" };
}

const STATE_LINE = {
  ACTIVE: "Quoting inside the limits.",
  REDUCING: "No new risk. Only cutting what is open.",
  HALTED: "Stopped. Every market is pulled. An operator must act.",
};

// The Trading state readout. Stale data never shows the last state (M1).
export function stateReadout(status, starting, nowMs) {
  if (starting) return { word: "STARTING", line: "no data yet: the agent has not ticked", accent: false, flap: false };
  if (!status || !status.trading_state) return { word: "UNKNOWN", line: "no status from the agent", accent: true, flap: false };
  const st = staleness(status, nowMs);
  if (st.stale) {
    return { word: "UNKNOWN (stale)", line: st.asOf ? `Last status as of ${st.asOf} UTC. The agent is not ticking.` : "The status has no valid time.", accent: true, flap: false };
  }
  return { word: status.trading_state, line: STATE_LINE[status.trading_state] ?? "", accent: status.trading_state !== "ACTIVE", flap: true, cause: causeWord(status.cause) };
}

// L1: the hash names the view. A bad escape (/board#%) never throws.
export function parseHash(hash) {
  let raw = String(hash ?? "").replace(/^#/, "");
  try { raw = decodeURIComponent(raw); } catch { /* keep the raw text */ }
  const [name, ...rest] = raw.split("=");
  const arg = rest.length ? rest.join("=") : null;
  if (name === "receipt") {
    const n = Number(arg);
    return { view: "board", arg, receipt: Number.isInteger(n) && n > 0 ? n : null };
  }
  const view = VIEW_IDS.includes(name) ? name : "board";
  if (name === "receipts" && /^\d+$/.test(arg ?? "") && Number(arg) > 0) return { view, arg: null, receipt: null, card: Number(arg) }; // #receipts=<seq>: that receipt alone, as a full card
  return { view, arg: (name === "rules" || name === "receipts") && arg ? arg : null, receipt: null }; // an empty value ("#receipts=") is no market // #rules=<market> and #receipts=<market> carry a market
}

// Every view the app can show besides the board. vercel.json rewrites one path per id (a test keeps the two in step).
export const VIEW_IDS = ["try", "rules", "audit", "receipts", "markets", "proof", "policy", "proves", "verify"];
// The design names two pages differently: /market is Markets, /judge is Judge try. Same page, one more path each.
export const VIEW_ALIASES = { market: "markets", judge: "try" };

// The view a page address names: a non-empty hash wins (the nav links are hashes); otherwise the first path part (/receipts, /rules/<market>).
export function parseLocation(pathname, hash) {
  if (String(hash ?? "").replace(/^#/, "") !== "") return parseHash(hash);
  const [first, ...rest] = String(pathname ?? "").split("/").filter(Boolean);
  const name = VIEW_ALIASES[first] ?? first;
  if (!VIEW_IDS.includes(name)) return parseHash("");
  let arg = null;
  if (name === "rules" && rest.length) { try { arg = decodeURIComponent(rest.join("/")); } catch { arg = rest.join("/"); } }
  if (name === "receipts" && rest.length === 1 && /^\d+$/.test(rest[0]) && Number(rest[0]) > 0) return { view: name, arg: null, receipt: null, card: Number(rest[0]) }; // /receipts/<seq>
  return { view: name, arg, receipt: null };
}

// Deep link: /board?rec=<seq>. Only a plain positive integer counts; anything else is ignored (the board opens as usual).
export function parseRec(search) {
  let v = null;
  try { v = new URLSearchParams(String(search ?? "")).get("rec"); } catch { return null; }
  return v !== null && /^[1-9]\d*$/.test(v) && Number.isSafeInteger(Number(v)) ? Number(v) : null;
}

// The selected decision: the wanted seq if it exists, else the newest. `missing` is true when a seq was asked for and is not there.
export function pickRecord(decisions, want) {
  if (!decisions.length) return { selRec: null, missing: want !== null && want !== undefined };
  const hit = want ? decisions.find((d) => d.seq === want) : null;
  return { selRec: hit ?? decisions[decisions.length - 1], missing: Boolean(want) && !hit };
}

// A market row as the record saw it: fair price, band, our orders and pull come from the record. Other orders were not recorded.
export function rowAtRecord(row, rec) {
  return { ...row, fair: rec.f ?? null, u: rec.u ?? null, ourBid: rec.b ?? null, ourAsk: rec.a ?? null, pulled: rec.k === "pull", foreign: [], stale: false,
    hasBook: false, venueBid: null, venueAsk: null, seed: false, held: heldOf(rec), cancelled: cancelledIn([{ seq: row.last?.seq ?? 0, rec }]) };
}

// Orders held back, from one record: "<side> held: <code>" (one side, the executor wording) or "not sent: <code>" (both). The side's
// price is the record's own b or a when it carries one; the executor drops a held side's price, so it is often null.
export function heldOf(rec) {
  const why = String(rec?.why ?? "");
  const out = [];
  for (const m of why.matchAll(/(?:^|;\s*)(bid|ask) held: (\w+)/g)) {
    const v = rec[m[1] === "bid" ? "b" : "a"];
    out.push({ side: m[1], price: isNum(v) ? v : null, code: m[2] });
  }
  const whole = /(?:^|;\s*)not sent: (\w+)/.exec(why);
  if (!out.length && whole) out.push({ side: null, price: null, code: whole[1] });
  return out;
}

// Our newest cancelled order that names a price ("cancelled bid 25c"), from decisions of one market. Null when none does.
export function cancelledIn(decisions) {
  for (let i = decisions.length - 1; i >= 0; i--) {
    const { seq, rec } = decisions[i];
    const why = String(rec.why ?? "");
    const named = /(?:^|\s)cancelled ([^;]*)/.exec(why);
    if (!named || !(rec.rph === "cancel" || why.startsWith("cancelled "))) continue;
    const hits = [...named[1].matchAll(/\b(bid|ask)\s+(\d+(?:\.\d+)?)c/g)];
    if (hits.length) { const m = hits[hits.length - 1]; return { side: m[1], price: Number(m[2]), seq, t: rec.t ?? null }; }
  }
  return null;
}

// L2: which views redraw their body on a poll. try and rules keep their page (the visitor may be typing or reading
// a diff); the header still updates there. Everything else is a list or a read-only page that must follow new records.
export const redrawsOnPoll = (view) => ["board", "audit", "receipts", "markets", "policy", "proof"].includes(view);

// d2: what a view body shows. The newest record seq, the record count, and the status without its time stamp, and whether it is stale (stale dims the body) (the
// time moves every poll and the header shows it). Same key, same body: no rewrite, nothing collapses.
// Fields of /status that change every tick or hold no body content (the header and /live show them): the time stamp, source
// ages, loss today, LLM spend, the per-market books and reference prices. They stay out of the key.
export const VOLATILE_STATUS = ["at", "source_ages_s", "loss_today_usd", "llm_spent_usd", "books", "ref_prices"];
export function redrawKey(_view, d, stale = false) {
  const status = { ...(d.status ?? {}) };
  for (const k of VOLATILE_STATUS) delete status[k];
  const rows = d.rows ?? [];
  return JSON.stringify([rows.length ? rows[rows.length - 1].seq : null, rows.length, d.starting, stale, status, d.topicCount ?? null, d.topicError ?? null]);
}
// A poll must not rebuild the page under a reader: scrolled down past the board, or typing in a box, the body waits (the header still
// updates). The key stays stale, so the next poll redraws as soon as the reader is back near the top and not typing.
export const READING_SCROLL_PX = 300;
// The board tour (tour.mjs) holds the page too while it is open: a redraw would pull its lit part from under it.
export const holdRedraw = ({ scrollY = 0, typing = false, tour = false } = {}) => tour || typing || scrollY > READING_SCROLL_PX;
export const needsRedraw = ({ drawn, view, lastKey, data, stale = false }) => !drawn || (redrawsOnPoll(view) && redrawKey(view, data, stale) !== lastKey);

// One row per market: /status gives the live book facts, the latest decision record of the run gives the choice.
export function boardRows(status, decisions, st = { stale: false, asOf: null }) {
  const live = status && !isStarting(status) && Array.isArray(status.markets) ? status.markets : [];
  const lastBy = new Map();
  for (const d of decisions) lastBy.set(d.rec.m, d);
  const ids = [...new Set([...live.map((m) => m.market), ...lastBy.keys()])];
  return ids.map((id) => {
    const m = live.find((x) => x.market === id) ?? null;
    const last = lastBy.get(id) ?? null;
    const foreign = m?.foreign ?? [];
    const seedAtBest = m?.best_bid != null && foreign.some(([p, , seed]) => seed && p === m.best_bid);
    return {
      market: id,
      title: m?.title ?? null,
      pulled: (status?.trading_state === "HALTED" && m !== null) || (m?.pulled ?? last?.rec.k === "pull"),
      venueBid: microsToCents(m?.best_bid ?? null),
      venueAsk: microsToCents(m?.best_ask ?? null),
      seed: seedAtBest,
      fair: m?.fair != null ? probToCents(m.fair) : last?.rec.f ?? null,
      u: m?.u != null ? probToCents(m.u) : last?.rec.u ?? null,
      ourBid: microsToCents(m?.our_bid ?? null),
      ourAsk: microsToCents(m?.our_ask ?? null),
      foreign: foreign.map(([p, usd, seed]) => ({ price: microsToCents(p), usd, seed })),
      books: status?.books?.[id] ?? null, // /status books: the public levels per side, [YES cents, USD]; names the side of an other order
      last,
      hasStatus: m !== null,
      hasBook: m !== null,
      held: heldOf(last?.rec),
      cancelled: cancelledIn(decisions.filter((d) => d.rec.m === id)),
      stale: m !== null && st.stale,
      asOf: st.asOf,
    };
  });
}

// --- timeline (1.4 #2) -----------------------------------------------------------------------------------

// Points of one market. A state record belongs to the account, not to a market: it is on this timeline only if it
// names this market (`m`). Other markets' records never leak in.
export function timelinePoints(decisions, states, market) {
  const mine = decisions.filter((d) => d.rec.m === market);
  const own = states.filter((s) => s.rec.m === market);
  const marks = [
    ...mine.map((d) => ({ seq: d.seq, t: d.rec.t, kind: d.rec.k, code: d.rec.code, f: d.rec.f, u: d.rec.u, b: d.rec.b, a: d.rec.a,
      ref: d.rec.ref, rj: d.rec.rj, tx: d.rec.tx, why: d.rec.why, rph: d.rec.rph })),
    ...own.map((s) => ({ seq: s.seq, t: s.rec.t, kind: "state", code: s.rec.cz, to: s.rec.to })),
  ].sort((x, y) => x.seq - y.seq);
  return marks;
}

// Age in words for a caption: "just now", "20 min", "3 h 5 min", "2 h".
export function ageWords(ms) {
  const m = Math.floor(Math.max(0, ms) / 60_000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min`;
  return m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m / 60} h`;
}

// The caption under the OUR ORDERS flap, short as the design has it, from real fields only: each live side with its age (from the record that
// placed the price it stands at now; no age when no record says so), "bid 25c \u2192 28c, 1 min" when the previous record's price of that side is known,
// and each held side as "ask held" with its plain reason in `title` (heldOf and the why templates). A side with no live order and no hold gives nothing.
// Returns [{ text, held, title }].
export function orderCaption(row, points, nowMs) {
  const lines = orderLines(points, nowMs, { bid: row.ourBid, ask: row.ourAsk });
  const out = [];
  for (const [side, price] of [["bid", row.ourBid], ["ask", row.ourAsk]]) {
    if (price === null || price === undefined) continue;
    const st = lines[side].standing;
    const since = st && Math.abs(st.price - price) < 1e-9 && Number.isFinite(st.sinceMs) ? st.sinceMs : null;
    const w = since === null ? null : ageWords(nowMs - since);
    const age = w === "just now" ? "new" : w;
    const moved = since !== null ? [...lines[side].ghosts].reverse().find((gh) => gh.kind === "moved" && gh.atMs === since) : null; // the move that put the price here
    // the flap shows the bid's price; with both sides live the ask's price rides in its caption ("ask 9.5c, 3 min")
    const label = side === "ask" && row.ourBid !== null && row.ourBid !== undefined ? `${side} ${cents(price)}` : side;
    out.push({ text: moved ? `${side} ${cents(moved.price)} \u2192 ${cents(price)}, ${age}` : age === null ? label : `${label}, ${age}`, held: false, title: null });
  }
  for (const hd of row.held ?? []) out.push({ text: `${hd.side ? `${hd.side} ` : ""}held`, held: true, title: plainReason({ code: hd.code }) });
  return out;
}

// The safety check that held a decision, in plain words: [short name, what it did]. Only the checks of pipeline step 4 (the Safety check). null otherwise.
const CHECK_NAME = { would_cross: "Waiting orders only", outside_tick_band: "Price band", bad_tick: "Price grid", resume_wait: "Wait after a cancel", live_order_cancel: "Legal price" };
export function heldCheck(rec) {
  const held = heldOf(rec)[0] ?? null;
  const code = held?.code ?? (rec?.k === "hold" ? rec.code : null);
  if (!code || !(code in CHECK_NAME)) return null;
  const side = held?.side ?? null;
  return { code, side, name: CHECK_NAME[code], did: side ? `held the ${side}` : "held the order", reason: plainReason({ code }), banner: side ? `A safety check stopped the ${side}` : "A safety check held this decision" };
}

// Rows of the SAFETY CHECKS column. Limits come from the config record's Policy summary; "now" values come from the NEWEST /status (so they are
// labelled with its age, never presented as the state at the record's time). A value either source lacks leaves its row's number out. Each row:
// { mark: "held" | "ok" | "over" | "limit", label, res }.
export function safetyRows(rec, cfg, status) {
  const num = (x) => (typeof x === "number" && Number.isFinite(x) && x >= 0 ? x : null);
  const rows = [];
  const hc = heldCheck(rec);
  const held = heldOf(rec)[0] ?? null;
  // a check of step 4 other than the two below that held this decision
  if (hc && hc.code !== "would_cross" && hc.code !== "outside_tick_band") rows.push({ mark: "held", label: hc.name, res: hc.did, title: hc.reason });
  // "Must not be taken at once": passed unless the record is a would_cross hold; the held price is the record's own, when it carries one
  // A decision that stopped BEFORE the safety step (a Seed hold, a Refuse, a Pull, no fair price) never reached these two checks: the same step-4 status
  // as the Steps panel decides, so the rows say "not reached" and not "passed".
  const reached = pipelineFor(rec ?? {}, 0)[3].status !== "notreached";
  const wc = hc?.code === "would_cross";
  rows.push(!reached ? { mark: "limit", label: "Must not be taken at once", res: "not reached" } : { mark: wc ? "held" : "ok", label: "Must not be taken at once",
    res: wc ? `held: ${held?.side ?? hc.side ?? "order"}${typeof held?.price === "number" ? ` ${cents(held.price)}` : ""}` : "passed", ...(wc ? { title: hc.reason } : {}) });
  // "Prices Prism allows, 5c to 95c": the venue's band (the ladder's constant); passed unless the record is an outside_tick_band hold. Numbers are the record's own.
  const tb = hc?.code === "outside_tick_band";
  const own = [["bid", rec?.b], ["ask", rec?.a]].filter(([, v]) => typeof v === "number");
  const inBand = (v) => v >= TICK_BAND[0] && v <= TICK_BAND[1];
  const outside = !tb && own.some(([, v]) => !inBand(v));
  const bandLabel = `Prices Prism allows, ${TICK_BAND[0]}c to ${TICK_BAND[1]}c`;
  rows.push(!reached ? { mark: "limit", label: bandLabel, res: "not reached" } : { mark: tb ? "held" : outside ? "over" : "ok", label: bandLabel,
    res: tb ? (typeof rec?.f === "number" ? `held: fair ${cents(rec.f)} is outside` : "held") : outside ? `outside: ${own.filter(([, v]) => !inBand(v)).map(([s, v]) => `${s} ${cents(v)}`).join(", ")}`
        : own.length ? `${own.map(([s, v]) => `${s} ${cents(v)}`).join(", ")} inside` : "no price in this record", ...(tb ? { title: hc.reason } : {}) });
  if (num(cfg?.inv) !== null) rows.push({ mark: "limit", label: "Most it may hold per market", res: `under USD ${usd2(cfg.inv)}` });
  if (num(cfg?.cap) !== null) {
    const used = num(status?.capital_used_usd);
    rows.push({ mark: used === null ? "limit" : used <= cfg.cap ? "ok" : "over", label: "Money in use", res: used === null ? `limit USD ${usd2(cfg.cap)}` : `USD ${usd2(used)} of ${usd2(cfg.cap)}` });
  }
  if (num(cfg?.dls) !== null) {
    const lost = num(status?.loss_today_usd);
    rows.push({ mark: lost === null ? "limit" : lost < cfg.dls ? "ok" : "over", label: "Loss limit per day", res: lost === null ? `limit USD ${usd2(cfg.dls)}` : `USD ${usd2(lost)} lost of ${usd2(cfg.dls)}` });
  }
  return rows;
}

// The holding line under a timeline: "holding: USD 0.00 · most it may hold: USD 1.00". x from /status holding_usd[market]; y from the config record's per-market
// limit (inv). null when /status has no holding for the market; the limit is left out when the config record lacks it.
export function holdingLine(status, cfgSummary, market) {
  const num = (v) => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null);
  const x = num(status?.holding_usd?.[market]), y = num(cfgSummary?.inv);
  if (x === null) return null;
  return `holding: USD ${usd2(x)}${y === null ? "" : ` \u00b7 most it may hold: USD ${usd2(y)}`}`;
}

// The Hedera trading account an HCS-14 UAID names in its nativeId ("...;nativeId=hedera:mainnet:0.0.123"): { network, account }, or null.
// A PAPER id ("uaid:paper:<run>") names no account, so it gives null.
export function accountOfUaid(uaid) {
  const m = /;nativeId=hedera:(mainnet|testnet):(\d+\.\d+\.\d+)(?:;|$)/.exec(String(uaid ?? ""));
  return m ? { network: m[1], account: m[2] } : null;
}

// The network a mirror node URL names ("mainnet" or "testnet"); null when it names neither (an empty or custom URL): a default is not data.
export const networkOfMirror = (url) => (/mainnet/i.test(url ?? "") ? "mainnet" : /testnet/i.test(url ?? "") ? "testnet" : null);

export function ageText(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.round(s / 60)}m`;
  return `${Math.floor(s / 3600)}h`;
}

const cancelledSides = (p) => {
  const named = /(?:^|\s)cancelled ([^;]*)/.exec(String(p.why ?? ""));
  if (!named || !(p.rph === "cancel" || String(p.why).startsWith("cancelled "))) return [];
  return ["bid", "ask"].filter((x) => new RegExp(`\\b${x}\\b`).test(named[1]));
};

// Our orders over time, from the records only. Per side: segments (a price held from a time to a time, `to` null = to now),
// ghosts (the old price after a Reprice, or the price a Pull took away) and the order that stands now, with how long it has
// stood and how often it moved. `live` is the /status view of this market ({bid, ask}, null = no order, undefined = unknown).
export function orderLines(points, nowMs, live = {}) {
  const side = (key, name) => {
    const segments = [], ghosts = [];
    let cur = null, pending = null;
    const close = (ms) => { if (cur) { cur.to = ms; segments.push(cur); } };
    for (const p of points) {
      const ms = Date.parse(p.t);
      if (p.kind === "state") continue;
      if (p.kind === "pull") {
        if (cur) { ghosts.push({ kind: "pulled", price: cur.price, atMs: ms, seq: p.seq, tx: p.tx }); close(ms); }
        cur = null; pending = null;
        continue;
      }
      const price = p[key];
      if (typeof price === "number") {
        if (cur && cur.price === price) continue;
        const old = cur?.price ?? pending?.price;
        const repriced = (cur?.repriced ?? pending?.repriced ?? -1) + 1;
        if (cur) close(ms);
        if (typeof old === "number") ghosts.push({ kind: "moved", price: old, atMs: ms, seq: p.seq, tx: p.tx ?? pending?.tx, dir: price > old ? "up" : "down", delta: Math.round(Math.abs(price - old) * 10) / 10 });
        cur = { price, from: ms, to: null, seq: p.seq, repriced };
        pending = null;
      } else if (cur && cancelledSides(p).includes(name)) {
        pending = { price: cur.price, repriced: cur.repriced, tx: p.tx };
        close(ms);
        cur = null;
      }
    }
    let standing = null;
    if (cur) {
      const gone = live[name] === null;
      if (gone) close(points.length ? Date.parse(points[points.length - 1].t) : nowMs);
      else { standing = { price: cur.price, sinceMs: cur.from, repriced: cur.repriced, seq: cur.seq }; segments.push(cur); }
    }
    return { segments, ghosts, standing };
  };
  return { bid: side("b", "bid"), ask: side("a", "ask") };
}

// The venue's best buy offer as this page has read it: the records do not keep the venue's book, so the only history is what the page itself saw while open.
// Adds a sample [{ ms, price (cents), seed }] when it is at least 5 s after the last one; keeps the newest 120. No price adds nothing.
export function addVenueSample(list, sample, minGapMs = 5000, cap = 120) {
  if (typeof sample?.price !== "number" || !Number.isFinite(sample.ms)) return list;
  const last = list[list.length - 1];
  if (last && sample.ms - last.ms < minGapMs) return list;
  return [...list, { ms: sample.ms, price: sample.price, seed: Boolean(sample.seed) }].slice(-cap);
}

export const hashscanBase = (mirrorBase) => `https://hashscan.io/${/testnet/.test(mirrorBase ?? "") ? "testnet" : "mainnet"}`;

// --- the AI's reading of the rules (receipt step 1, ticket 25 item 2c) ----------------------------------------
// One plain line from the STORED read fields (GET /rules: venue_read, ref_read). The wording is a fixed map per field value; a field
// that is absent or "other" leaves its words out. Nothing is added that the read does not hold.
const READ_SOURCES = { chainlink: "Chainlink", cf_benchmarks_brti: "CF Benchmarks BRTI", binance: "Binance", deribit_index: "Deribit index",
  saucerswap: "SaucerSwap", fomc_statement: "FOMC statement", bls: "BLS" };
const OBSERVATION = {
  single_reading: (src) => (src ? `one ${src} price` : "one price"),
  average_window: (src) => (src ? `an average of ${src} prices` : "an average of prices"),
  any_time_in_period: (src) => (src ? `any ${src} price in the period` : "any price in the period"),
  decision_outcome: (src) => (src ? `the ${src} decision` : "the decision"),
  official_release: (src) => (src ? `the ${src} release` : "the release"),
};
const TIME_JOIN = { any_time_in_period: "until", average_window: "ending at" }; // the stored time of these two is the END of the period or window
const COMPARISON = { ge: "at or above", gt: "above", le: "at or below", lt: "below", change_any: "any change", no_change: "no change" };
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MATCH_WORD = { SAME: "same event", ADJUSTABLE: "adjustable difference", DIFFERENT: "different event", NO_REFERENCE: "no reference" };

function readPhrase(read) {
  if (!read || typeof read !== "object") return null;
  const make = OBSERVATION[read.observation];
  const src = READ_SOURCES[read.data_source] ?? null;
  const parts = [];
  if (make) {
    const t = typeof read.observation_time_utc === "string" ? new Date(read.observation_time_utc) : null;
    const when = t && Number.isFinite(t.getTime()) ? ` ${TIME_JOIN[read.observation] ?? "at"} ${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")} UTC, ${MONTHS[t.getUTCMonth()]} ${t.getUTCDate()}` : "";
    parts.push(make(src) + when);
  }
  const cmp = COMPARISON[read.comparison];
  const needsNumber = ["ge", "gt", "le", "lt"].includes(read.comparison);
  const hasNumber = typeof read.threshold === "number" && Number.isFinite(read.threshold);
  if (cmp && (!needsNumber || hasNumber)) { // "at or above" without its number says nothing: both go
    const num = typeof read.threshold === "number" && Number.isFinite(read.threshold) ? ` ${read.threshold.toLocaleString("en-US", { maximumFractionDigits: 10 })}` : "";
    const cur = num && (read.quote_currency === "USD" || read.quote_currency === "USDT") ? ` ${read.quote_currency}` : "";
    parts.push(`${cmp}${num}${cur}`);
  }
  if (typeof read.reference_period === "string" && read.reference_period) parts.push(`for ${read.reference_period}`);
  return parts.length ? parts.join(", ") : null;
}
export function readLine(read) {
  const p = readPhrase(read);
  return p === null ? null : `${p}.`;
}

// The lines of step 1: the venue read, then (for a Refuse or a rejected reference) each rejected reference's read with its match
// class and name. `rows` is GET /rules/<market> (null when not served). No stored read: the stored clause, labelled by what it is.
export function aiReadLines(rec, rows) {
  const list = Array.isArray(rows) ? rows : [];
  const out = [];
  const CHANGED = " (rules changed since this record; current read)";
  const rh = Array.isArray(rec.rh) && rec.rh.length ? rec.rh : null; // the record's rule text hashes: venue first, then each reference
  const venueRow = list.find((r) => readLine(r.venue_read) !== null);
  const venue = venueRow ? readLine(venueRow.venue_read) : null;
  const venueChanged = Boolean(venueRow && rh && venueRow.venue_hash8 && venueRow.venue_hash8 !== rh[0]);
  const clause = (text, kind) => {
    const pre = clausePreview(text);
    if (!pre) return null;
    return { label: kind === "best-match quote" ? "AI read (quote):" : "Rule check:", text: pre.cut ? `${pre.text} (cut preview)` : pre.text };
  };
  if (venue) out.push({ label: "AI read:", text: `${venue}${venueChanged ? CHANGED : ""}` });
  const wantsRejected = rec.k === "refuse" || (Array.isArray(rec.rj) && rec.rj.length > 0);
  if (wantsRejected && list.length) {
    for (const r of list.filter((x) => x.match === "DIFFERENT")) {
      const phrase = readPhrase(r.ref_read);
      const tail = `: ${MATCH_WORD[r.match]} (${refHeading(r.ref)}).${rh && r.ref_hash8 && !rh.slice(1).includes(r.ref_hash8) ? CHANGED : ""}`;
      if (phrase) out.push({ label: "AI read:", text: `${phrase}${tail}` });
      else {
        const c = clause(r.clause, r.clause_kind);
        if (c) out.push({ label: c.label, text: `${c.text}${tail}` });
      }
    }
  } else if (!list.length && rec.cl) {
    const c = clause(rec.cl, null); // the record alone cannot say if its clause is a quote
    if (c) out.push(c);
  }
  return out;
}
