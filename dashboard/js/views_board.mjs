// The /board main view: board rows, ladder grid, selected strip with the why sentence, receipt, timeline.
import { h, flap, link, utc } from "./dom.mjs";
import {
  shortLine, holdingLine, heldCheck, safetyRows, ACCENT_KINDS, NEUTRAL_KINDS, cents, kindWord, headline, orderAction, whySentence, plainReason, previousDecision, hasPrices, hedgeLine, eventLine, refHeading, pipelineFor, clausePreview, aiReadLines,
  shortMarket, timelinePoints, addVenueSample, plainRefs, causeWord, closeOf, orderLines, hashscanBase, rowAtRecord, proofSteps, orderCaption,
} from "./model.mjs";
import { tourBanner, tourSteps, openTour } from "./tour.mjs";
import { ladderView, timelineSvg, groupMarkers, seedLevelsOf, dayStripSvg, dayLegend } from "./charts.mjs";
const withClassName = (el, c) => { el.setAttribute("class", c); return el; };
import { liveNotes, freshness } from "./live.mjs";

const TICKERS = ["BTC", "ETH", "HBAR", "SAUCE", "SOL", "FED"];
export function ticker(title, id) {
  const t = String(title ?? "");
  for (const k of TICKERS) if (new RegExp(`\\b${k}\\b`, "i").test(t)) return k;
  if (/bitcoin/i.test(t)) return "BTC";
  if (/federal reserve|fomc/i.test(t)) return "FED";
  const word = /\b[A-Z][A-Za-z]{2,}\b/.exec(t.replace(/^Will (the )?/i, ""));
  return word ? word[0].slice(0, 5).toUpperCase() : shortMarket(id).slice(0, 4).toUpperCase();
}

// The record of the decision before `d` in the same market, to tell how a reprice moved.
const prevRec = (ctx, d) => previousDecision(ctx.run.decisions, d.seq, d.rec.m, hasPrices)?.rec ?? null;

const flapOf = (txt, size = "s", accent = false, key = null, neutral = false, tone = null) => flap(txt, { size, accent, key, neutral, blue: tone === "blue", ours: tone === "ours", book: tone === "book" });
const fmtTime = (t) => (t ? utc(t) : "");

// A record's HashScan page is its transaction, by the consensus time the mirror node gave it (the topic/message form is a dead page). PAPER or a row
// without a consensus time gets no link.
export function hashscanRecord(ctx, seq) {
  if (ctx.cfg.MODE !== "LIVE") return null;
  const row = (ctx.run?.decisions ?? ctx.data?.rows ?? []).find((r) => r.seq === seq) ?? (ctx.data?.rows ?? []).find((r) => r.seq === seq);
  return row?.consensus ? `${hashscanBase(ctx.cfg.MIRROR_BASE_URL)}/transaction/${encodeURIComponent(row.consensus)}` : null;
}
export function hashscanTx(ctx, tx) {
  return `${hashscanBase(ctx.cfg.MIRROR_BASE_URL)}/transaction/${encodeURIComponent(tx)}`;
}

function recordCell(ctx, d) {
  if (!d) return h("div", { class: "cell" });
  const url = hashscanRecord(ctx, d.seq);
  return h("div", { class: "cell" },
    h("span", { style: "font-weight:700;font-size:14px" }, h("span", { class: "m-hcs" }), `#${d.seq}`),
    url ? link(url, "HashScan", { style: "font-size:12px" }) : h("span", { class: "sub" }, ctx.cfg.MODE === "LIVE" ? "" : "PAPER log"));
}

// The market header strip (design): the selected market's title, a tab for each market on the board (a click does what a click on its board row does), and when
// Prism closes it. One market has no tab bar. No close time in the title: none is shown and nothing is said about it.
function marketStrip(ctx) {
  const sel = ctx.selRec.rec.m, row = ctx.rows.find((r) => r.market === sel);
  const title = shortLine(row?.title) ?? `market ${shortMarket(sel)}`, close = closeOf(row?.title);
  const open = (r) => { location.hash = r.last ? `receipt=${r.last.seq}` : "board"; };
  const tabs = ctx.rows.length > 1
    ? h("div", { class: "ms-tabs", role: "tablist", "aria-label": "Choose a market" }, ctx.rows.map((r) => h("button", { type: "button", class: "ms-tab", role: "tab", "aria-selected": r.market === sel ? "true" : "false",
        title: r.title ?? shortMarket(r.market), onclick: () => open(r) }, ticker(r.title, r.market))))
    : null;
  return h("section", { class: "mstrip", "data-strip": "1", "aria-label": "Market" },
    h("h2", { class: "ms-title" }, title), tabs,
    close ? h("span", { class: "ms-close" }, "Prism closes ", h("b", {}, close)) : null);
}

function boardRow(ctx, row, selected) {
  const d = row.last;
  const rec = d?.rec;
  const name = row.title ?? `market ${shortMarket(row.market)}`;
  const kind = rec ? kindWord(rec.k) : "NONE YET";
  const noData = h("span", { class: "nodata" }, "no data yet");
  const ours = row.pulled ? flapOf("WITHDRAWN", "s", true, `r:${row.market}:o`)
    : row.ourBid !== null || row.ourAsk !== null ? flapOf(`${row.ourBid !== null ? row.ourBid : row.ourAsk}c`, "s", false, `r:${row.market}:o`, false, "ours") // one price, as the design: the bid; with only an ask live, the ask
    : row.hasStatus ? h("span", { class: "nodata" }, "no order") : noData;
  const more = ctx.run.decisions.filter((x) => x.rec.m === row.market).length - 1;
  const nowMs = ctx.nowMs ?? Date.now();
  const caption = row.pulled ? [] : orderCaption(row, timelinePoints(ctx.run.decisions, ctx.run.states, row.market), nowMs);
  const live = (node) => (row.stale ? h("span", { class: "stale" }, node) : node);
  const asOfTxt = row.stale ? ` as of ${row.asOf ?? "unknown"}` : "";
  const el = h("div", {
    class: "board-row", role: "button", tabindex: "0", "aria-pressed": selected ? "true" : "false",
    "aria-label": `${name}: ${kind}`,
    onclick: () => { location.hash = d ? `receipt=${d.seq}` : "board"; },
    onkeydown: (e) => { if ((e.key === "Enter" || e.key === " ") && d) { e.preventDefault(); location.hash = `receipt=${d.seq}`; } },
  },
    h("div", { class: "cell" }, flapOf(ticker(row.title, row.market), "s", false, `r:${row.market}:t`), h("span", { class: "sub", title: name }, name)),
    h("div", { class: "cell" },
      row.venueBid !== null ? live(h("span", {}, flapOf(`${row.venueBid}c`, "s", false, `r:${row.market}:vb`, false, row.seed ? "book" : null), row.seed ? h("span", { class: "seedtag", title: "Seed order: Prism\u2019s own" }, "Seed") : null)) : (row.hasStatus ? h("span", { class: "nodata" }, "no buy offers") : noData),
      h("span", { class: "sub" }, row.hasStatus ? `${row.venueAsk !== null ? `best sell offer ${row.venueAsk}c` : "no sell offers"}${asOfTxt}` : "")),
    h("div", { class: "cell" },
      row.fair !== null ? live(flapOf(`${row.fair}c`, "s", false, `r:${row.market}:f`, false, "blue")) : h("span", { class: "nodata" }, "no fair price"),
      h("span", { class: "sub" }, row.fair !== null && row.u !== null ? `give or take ${cents(row.u)}${asOfTxt}` : "")),
    h("div", { class: "cell" }, live(ours),
      h("span", { class: "sub ocap" }, caption.length ? [...caption.flatMap((c, i) => [i ? " \u00b7 " : null, h("span", { class: c.held ? "m-held" : "m-off", ...(c.title ? { title: c.title } : {}) }), c.held ? h("span", { title: c.title ?? null }, c.text) : c.text]), asOfTxt] : "")),
    h("div", { class: "cell" }, flapOf(kind, "s", rec ? ACCENT_KINDS.has(rec.k) : false, `r:${row.market}:d`, rec ? NEUTRAL_KINDS.has(rec.k) : false),
      h("span", { class: "sub" }, rec ? `${rec.code ?? ""}${more > 0 ? `  ${more} more` : ""}` : "")),
    h("div", { class: "cell" }, d ? flapOf(fmtTime(rec.t).slice(0, 5), "xs", false, `r:${row.market}:time`) : null),
    recordCell(ctx, d),
    h("div", { class: "cell" }, rec?.tx ? [h("span", { style: "font-size:12.5px;font-weight:600" }, h("span", { class: "m-on" }), "on Hedera"), link(hashscanTx(ctx, rec.tx), "HashScan", { style: "font-size:12px" })] : null));
  return el;
}

export function renderBoard(ctx) {
  const root = h("div", {});
  const banner = tourBanner({ onTake: () => openTour({ steps: tourSteps({ mode: ctx.cfg.MODE, count: ctx.data?.count ?? null }), query: (sel) => document.querySelector(sel) }) });
  if (banner) root.append(banner);
  root.append(h("div", { class: "key", "aria-label": "Key" },
    h("span", {}, h("span", { class: "m-on" }), ctx.cfg.MODE === "LIVE" ? "on Hedera (HashScan link)" : "transaction link (LIVE only)"),
    h("span", {}, h("span", { class: "m-off" }), ctx.cfg.MODE === "LIVE" ? "order (signed, not on Hedera)" : "order (signed)"),
    h("span", {}, h("span", { class: "m-hcs" }), ctx.cfg.MODE === "LIVE" ? "record on Hedera" : "record in the PAPER log"),
    h("span", {}, h("span", { class: "m-held" }), "held by a safety check"),
    h("span", {}, "marks are shapes, not colours")));
  if (ctx.stale.stale && ctx.data.status) {
    root.append(h("div", { class: "banner" }, `The live columns below are greyed: they are from the last status${ctx.stale.asOf ? ` as of ${ctx.stale.asOf} UTC` : ""} and are not current.`));
  }
  if (ctx.data.starting) {
    root.append(h("div", { class: "banner" }, "The agent has not made its first tick. Nothing below is a live price."));
  }
  if (ctx.recMissing) root.append(h("p", { class: "banner", role: "status" }, "no such record"));
  const selRow = ctx.selRec ? ctx.selRec.rec.m : ctx.rows[0]?.market;
  const board = h("div", { class: "board", "aria-label": "Markets" },
    h("div", { class: "board-head" }, ...["MARKET", "BEST BUY OFFER", "FAIR PRICE", "OUR ORDERS", "DECISION", "TIME UTC", "RECORD", ctx.cfg.MODE === "LIVE" ? "HEDERA TX" : "TX"].map((t) => h("span", {}, t))));
  if (ctx.rows.length === 0) board.append(h("div", { class: "board-row", style: "cursor:default" }, h("span", { class: "nodata" }, "No market and no decision record yet.")));
  for (const row of ctx.rows) board.append(boardRow(ctx, row, row.market === selRow));
  root.append(board);

  // design order: market rows, the selected decision, the timeline, ONE ladder, the receipt card, then the decision feed
  if (ctx.selRec) {
    const card = renderEventCard(ctx);
    if (card) root.append(card);
    root.append(marketStrip(ctx));
    root.append(renderDecision(ctx));
    root.append(renderTimeline(ctx));
  }
  root.append(renderLadder(ctx));
  if (ctx.selRec) {
    root.append(renderReceipt(ctx, { detailOnly: true }));
    root.append(renderFeedFor(ctx));
  }
  return root;
}

// A past record was picked (a marker or a feed row): one sentence about it, a way back to the live board, a link to share.
// The newest decision is the live state: no card.
const eventCardShown = (ctx) => {
  const newest = ctx.run.decisions[ctx.run.decisions.length - 1];
  return Boolean(ctx.selRec && newest && ctx.selRec.seq !== newest.seq);
};
export function renderEventCard(ctx) {
  const d = ctx.selRec;
  if (!eventCardShown(ctx)) return null;
  const row = ctx.rows.find((r) => r.market === d.rec.m);
  const e = eventLine(d.rec, ticker(row?.title, d.rec.m), prevRec(ctx, d));
  return h("section", { class: "event-card", "aria-label": "Event card" },
    h("p", { class: "event-line" }, `#${d.seq} · ${e.text}`, e.tx ? [" ", link(hashscanTx(ctx, e.tx), "\u2197")] : null),
    h("div", { class: "event-actions" }, h("a", { class: "btn ghost", href: `${ctx.baseUrl ?? ""}#board` }, "Back to live"), copyLink(ctx, d.seq)));
}

// The selected decision: flap word, the one why sentence, the timed proof line, the pipeline with its caption.
export function renderDecision(ctx) {
  const d = ctx.selRec;
  const rec = d.rec;
  const row = ctx.rows.find((r) => r.market === rec.m);
  const title = row?.title ?? `market ${shortMarket(rec.m)}`;
  const reason = plainReason(rec);
  const line = proofLine(ctx, d);
  const tk = ticker(row?.title, rec.m);
  const more = ctx.run.decisions.filter((x) => x.rec.m === rec.m).length - 1; // the other records of this market in this run
  const short = shortLine(row?.title) ?? title;
  const live = ctx.cfg.MODE === "LIVE";
  const rawBits = [rec.why ? String(rec.why) : null, reason && !whySentence(rec, null, prevRec(ctx, ctx.selRec)).includes(reason) ? reason : null].filter(Boolean);
  return h("section", { class: "sec decision", "aria-label": "Selected decision" },
    h("div", { class: "sel-grid" },
      h("div", { class: "sel-left" },
        h("span", { class: "label" }, `Selected \u00b7 ${tk} \u00b7 Record #${d.seq}${live ? " on Hedera" : ""}`),
        flap(kindWord(rec.k), { size: "m", accent: ACCENT_KINDS.has(rec.k), neutral: NEUTRAL_KINDS.has(rec.k) }),
        h("span", { class: "sel-title", title }, short),
        h("span", { class: "sel-sub" }, `${ctx.cfg.MODE} \u00b7 ${headline(rec)}`),
        more > 0 ? h("a", { class: "sel-more", href: `#receipts=${encodeURIComponent(rec.m)}` }, `${more} more on this market`) : null,
        eventCardShown(ctx) ? null : copyLink(ctx, d.seq)), // the event card holds the one Copy link
      h("div", { class: "sel-right" },
        h("p", { class: "why" }, whySentence(rec, row?.title ? short : null, prevRec(ctx, ctx.selRec))), // the short line names the market, not the whole question
        line,
        rawBits.length ? h("details", { class: "rec-text", "data-key": `sel:${d.seq}` }, h("summary", { class: "small" }, "record text"), rawBits.map((x) => h("span", { class: "small mono" }, x))) : null,
        h("div", { class: "strip" }, pipelineBlock(rec, d.seq, ctx)))));
}

// D1: the board shows ONE ladder, the selected market, with an auto price range. The grid stays on #markets.
export function renderLadder(ctx) {
  const m = ctx.selRec ? ctx.selRec.rec.m : ctx.rows[0]?.market;
  const row = ctx.rows.find((r) => r.market === m);
  if (!row) return h("div", {});
  return h("section", { class: "sec", "aria-label": "Decision ladder" },
    h("div", { class: "sec-head" }, h("h2", {}, `Now: ${ticker(row.title, row.market)} order ladder`)),
    h("div", { class: "ladders wide" }, ladderCard(ctx, row, true)));
}

function field(k, v, sub, linkEl) {
  return [h("dt", {}, k), h("dd", {}, v, sub ? h("span", { class: "sub" }, sub) : null, linkEl ?? null)];
}

const defaultCopy = (t) => navigator.clipboard.writeText(t);
export const recordUrl = (ctx, seq) => `${ctx.baseUrl ?? ""}?rec=${seq}`;

// "Copy link": writes the deep link for this record. The label is set as text only.
function copyLink(ctx, seq) {
  const status = h("span", { class: "small", role: "status" });
  const btn = h("button", { type: "button", class: "copy-link", "aria-label": `Copy link to record #${seq}`,
    onclick: async () => {
      try { await (ctx.copyText ?? defaultCopy)(recordUrl(ctx, seq)); status.textContent = "Link copied"; } catch { status.textContent = `Copy failed: ${recordUrl(ctx, seq)}`; }
    } }, "Copy link");
  return h("div", { class: "copy" }, btn, status);
}

// The orders of this market that the records show standing after record `seq`: { bid, ask } each { price, sinceMs, seq } or null (none after a pull).
function standingOrders(ctx, market, seq, atMs) {
  const upTo = ctx.run.decisions.filter((x) => x.seq <= seq), states = (ctx.run.states ?? []).filter((x) => x.seq <= seq);
  const lines = orderLines(timelinePoints(upTo, states, market), atMs, {});
  return { bid: lines.bid.standing, ask: lines.ask.standing };
}

// The timed proof line (decided ... · cancel ... · log #n), shared by the selected block and the standalone receipt card.
function proofLine(ctx, d) {
  const rec = d.rec;
  const steps = proofSteps(rec, d.seq, d.consensus, ctx.cfg.MODE);
  const hcsUrl = hashscanRecord(ctx, d.seq);
  const line = h("p", { class: "proof small", "aria-label": "Timed proof line" });
  steps.forEach((st, i) => {
    if (i > 0) line.append(" \u00b7 ");
    line.append(st.text);
    if (st.tx) line.append(" ", link(hashscanTx(ctx, st.tx), "HashScan"));
    if (st.hcs && hcsUrl) line.append(" ", link(hcsUrl, "HashScan"));
  });
  return line;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// "06:48:47 UTC, Dec 6" from the record's own time; the time as stored when it does not parse.
const recTimeText = (t) => { const ms = Date.parse(t ?? ""); if (!Number.isFinite(ms)) return t ?? ""; const d = new Date(ms); return `${utc(new Date(ms).toISOString())} UTC, ${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}`; };

export function renderReceipt(ctx, { detailOnly = false } = {}) {
  const d = ctx.selRec;
  const rec = d.rec;
  const row = ctx.rows.find((r) => r.market === rec.m);
  const title = row?.title ?? `market ${shortMarket(rec.m)}`;
  const pre = clausePreview(rec.cl);
  const url = hashscanRecord(ctx, d.seq);
  const clauseDd = pre
    ? [pre.text, pre.cut ? h("span", { class: "sub" }, "cut preview, not the whole rule") : null,
       link(`#rules=${rec.m}`, pre.cut ? "Full clause in the rule diff" : "Open the rule diff", { class: "sub" })]
    : ["none"];
  const MATCH_WORD = { SAME: "Same event", ADJUSTABLE: "Same event, price adjusted", DIFFERENT: "Different event" };
  const plainRows = h("dl", { class: "kv" },
    ...(rec.mc ? field("Same event?", MATCH_WORD[rec.mc] ?? rec.mc) : []),
    ...field("Fair price", rec.f !== undefined ? cents(rec.f) : "none", rec.u !== undefined ? `give or take ${cents(rec.u)}, price buffer ${cents(rec.d)}` : null),
    ...(rec.b !== undefined || rec.a !== undefined
      ? [...(rec.b !== undefined ? field("Our bid", cents(rec.b), rec.s !== undefined ? `size ${rec.s}` : null) : []), ...(rec.a !== undefined ? field("Our ask", cents(rec.a), rec.s !== undefined ? `size ${rec.s}` : null) : [])]
      : field("Our order", orderAction(rec).line)),
    ...(plainReason(rec) ? field("Reason", plainReason(rec)) : []),
    ...field("Log code", rec.code ?? "none"));
  const techRows = h("dl", { class: "kv" },
    field("Rule match", rec.mc ?? "none"),
    h("dt", {}, "Clause"), h("dd", {}, ...clauseDd),
    field("References used", rec.ref?.length ? rec.ref.map(plainRefs).join(", ") : "none", rec.src1 ? "one source only" : null),
    field("Rejected", rec.rj?.length ? rec.rj.join(", ") : "none", rec.rn !== undefined ? `${rec.rn} reference(s) in total` : null),
    field("Rule text hashes", rec.rh?.length ? rec.rh.join(" ") : "none", rec.rh?.length ? "first 8 hex: the market's own rules, then each reference" : "no rules were read for this decision"),
    field("AI check", rec.rv ? `${rec.rv.v === "hold" ? "held" : "proceed"}` : "not needed", rec.rv?.c ?? null),
    rec.tk ? field("Take target", String(rec.tk.id), `age ${rec.tk.age}s, fair then ${cents(rec.tk.ff)}, price ${cents(rec.tk.p)}`) : [],
    rec.sp !== undefined ? field("Staleness proof", String(rec.sp), rec.sxg !== undefined ? `size times gap USD ${rec.sxg}` : null) : [],
    rec.lat !== undefined ? field("Latency", typeof rec.lat === "object" ? JSON.stringify(rec.lat) : `${rec.lat} ms`) : []);
  const rawBits = [rec.why ? String(rec.why) : null].filter(Boolean);
  const hc = heldCheck(rec);
  const cfgSum = ctx.run.config?.rec.cfg ?? null, status = ctx.data?.status ?? null;
  const at = status ? Date.parse(status.at) : NaN;
  const nowNote = Number.isFinite(at) ? `Limits are from the config record. "Now" numbers are from the newest status (status ${Math.max(0, Math.round(((ctx.nowMs ?? Date.now()) - at) / 1000))} s old).` : null;
  const safety = safetyRows(rec, cfgSum, Number.isFinite(at) ? status : null);
  // the orders of ours that stand from an EARLIER record ("Bid: 5.5c stays, waiting since 14:12 (#212)"), by the same rule as the board caption
  const st = standingOrders(ctx, rec.m, d.seq, Date.parse(rec.t ?? ""));
  const stays = ["bid", "ask"].map((side) => ({ side, o: st[side] })).filter(({ o }) => o && o.seq !== d.seq && Number.isFinite(o.sinceMs) && !(rec.k === "pull"))
    .map(({ side, o }) => ({ label: `${side[0].toUpperCase()}${side.slice(1)}`, res: `${cents(o.price)} stays, waiting since ${utc(new Date(o.sinceMs).toISOString()).slice(0, 5)} (#${o.seq})` }));
  const MARK = { held: "\u258c", ok: "\u2713", over: "\u2715", limit: "\u00b7" };
  const head = h("div", { class: "rc-head" },
    detailOnly ? null : flap(kindWord(rec.k), { size: "m", accent: ACCENT_KINDS.has(rec.k), neutral: NEUTRAL_KINDS.has(rec.k) }),
    h("div", { class: "meta" }, h("span", { class: "label" }, `Decision receipt \u00b7 ${ctx.cfg.MODE}${hc ? " \u00b7 stopped by a safety check" : ""}`),
      h("span", { style: "font-size:16px;font-weight:600", title }, row?.title ? shortLine(row.title) : title),
      hc ? h("span", { class: "rc-pill", title: hc.reason ?? null }, hc.banner) : null),
    h("div", { class: "right" }, h("div", { class: "seq" }, `Record #${d.seq}${ctx.cfg.MODE === "LIVE" ? " on Hedera" : ""}`), h("div", { class: "sub" }, recTimeText(rec.t)),
      detailOnly ? link(`#receipts=${d.seq}`, "Open this receipt alone", { class: "sub" }) : copyLink(ctx, d.seq)));
  const el = h("article", { class: "receipt", "aria-label": "Decision receipt", id: "receipt" },
    head,
    detailOnly ? null : h("p", { class: "rc-why" }, whySentence(rec, row?.title ? shortLine(row.title) : title, prevRec(ctx, d))), // the short line names the market, as in the Selected block
    detailOnly ? null : h("div", { class: "rc-sec" }, proofLine(ctx, d)),
    detailOnly ? null : h("div", { class: "rc-sec" }, pipelineBlock(rec, d.seq, ctx)),
    h("div", { class: "rc-cols" },
      h("div", {}, h("div", { class: "label", style: "border-top:2px solid var(--ink);padding-top:8px;margin-bottom:4px" }, "Rules and price"), plainRows, techRows,
        rawBits.length ? h("details", { class: "rec-text", "data-key": `rc:${d.seq}` }, h("summary", { class: "small" }, "record text"), rawBits.map((x) => h("span", { class: "small mono" }, x))) : null),
      h("div", { class: "rc-safety" }, h("div", { class: "label", style: "border-top:2px solid var(--ink);padding-top:8px;margin-bottom:4px" }, "Safety checks"),
        safety.map((r) => h("div", { class: `chk chk-${r.mark}`, title: r.title ?? null }, h("span", { class: "chk-mark" }, MARK[r.mark]), h("span", {}, r.label), h("span", { class: "chk-res" }, r.res))),
        ["inv", "cap", "dls"].every((k) => typeof cfgSum?.[k] !== "number") ? h("p", { class: "small" }, "No limits in the config record.") : null,
        stays.map((r) => h("div", { class: "chk chk-limit" }, h("span", { class: "chk-mark" }, "\u00b7"), h("span", {}, r.label), h("span", { class: "chk-res" }, r.res))),
        nowNote ? h("p", { class: "small" }, nowNote) : null)),
    h("div", { class: "rc-sec" }, h("div", { class: "label" }, h("span", {}, ctx.cfg.MODE === "LIVE" ? "On Hedera and Prism" : "Recorded locally")),
        h("div", {}, h("span", { class: "m-hcs" }), url ? link(url, `HCS record #${d.seq}, HashScan`) : `${ctx.cfg.MODE === "LIVE" ? "HCS record" : "PAPER log line"} #${d.seq}`,
          url ? null : h("span", { class: "small" }, ctx.cfg.MODE === "LIVE" ? "" : "  This is a local PAPER log. It is not on Hedera.")),
        rec.tx ? h("div", {}, h("span", { class: "m-on" }), link(hashscanTx(ctx, rec.tx), "on-chain transaction, HashScan")) : h("div", { class: "small" }, "No on-chain transaction for this decision.")),
    h("div", { class: "rc-foot" }, h("span", {}, `consensus/log time ${rec.t ?? ""}`), h("span", {}, "ri ", h("span", { class: "mono" }, rec.ri ?? "")), h("span", {}, "id ", h("span", { class: "mono" }, rec.id ?? "")),
      h("span", { style: "margin-left:auto" }, `${ctx.cfg.MODE} data`)));
  return el;
}

// Ticket 26: the live layer (public depth, our read ages, the agent's fair price) is held in one place by app.mjs.
let live = null;
let lastCtx = null;
export function setLive(l) { live = l; }

// A live frame arrived: swap only the timeline, so the rest of the page and its scroll stay as they are.
export function refreshTimeline() {
  const old = globalThis.document?.querySelector?.(".tl");
  if (!old || !lastCtx?.selRec) return;
  const box = old.querySelector(".scroll");
  const atEnd = !box || box.scrollLeft + box.clientWidth >= box.scrollWidth - 4;
  const fresh = renderTimeline(lastCtx);
  old.replaceWith(fresh);
  const nb = fresh.querySelector(".scroll");
  if (nb && atEnd) nb.scrollLeft = nb.scrollWidth;
}

function liveNote(st) {
  if (!live) return null;
  if (st.unavailable) return h("p", { class: "note live-src" }, "Live market layer: not available for this market.");
  const notes = liveNotes(st);
  if (!notes.length) return h("p", { class: "note live-src" }, "Live market layer: reading...");
  return h("div", { class: "live-src", "data-live-sources": "1" },
    h("ul", {}, notes.map((n) => h("li", { class: n.state === "ok" ? "" : "warn", "data-source-state": n.state }, `${n.name}: ${n.label}`))),
    st.still ? h("p", { class: "note" }, "Still frame: your system asks for less motion. Reload the page to read again.") : null);
}

const venueSeen = new Map(); // market -> the best buy offers this page has read, [{ ms, price, seed }] (the records do not keep the venue's book)
// The holding row as the design: "holding: USD 0.00", a line to the limit with the held part filled, "most it may hold: USD 1.00". Built from the one
// holdingLine sentence (its " \u00b7 " is kept for a screen reader). No limit in the config: only the holding word.
function holdingRow(sentence) {
  const m = /^(holding: USD ([\d.]+))(?: \u00b7 (most it may hold: USD ([\d.]+)))?$/.exec(sentence);
  if (!m) return h("p", { class: "small tl-holding tl-hold", "data-holding": "1" }, sentence);
  const held = Number(m[2]), cap = m[4] === undefined ? null : Number(m[4]);
  return h("div", { class: "small tl-holding tl-hold", "data-holding": "1" },
    h("b", { class: "tl-hold-now" }, m[1]),
    ...(cap === null ? [] : [h("span", { class: "sr-only" }, " \u00b7 "), h("span", { class: "tl-hold-track", "aria-hidden": "true" }, h("i", { class: "tl-hold-fill", style: `width:${cap > 0 ? Math.min(100, (held / cap) * 100) : 100}%` })), h("span", { class: "tl-hold-max" }, m[3])]));
}

const xhMemo = { market: null, pos: null }; // the crosshair stays across a live-frame redraw of the same market's chart
export function renderTimeline(ctx) {
  lastCtx = ctx;
  const rec = ctx.selRec.rec;
  if (xhMemo.market !== rec.m) { xhMemo.market = rec.m; xhMemo.pos = null; }
  if (live) void live.watch(rec.m);
  const st = live ? live.state() : { data: null };
  const row = ctx.rows.find((r) => r.market === rec.m);
  const pts = timelinePoints(ctx.run.decisions, ctx.run.states, rec.m);
  // the hover reading sits in the title row (it covers no label); with no pointer on the chart the row keeps its plain description
  const sub = "fair price and band, our orders with their age, one marker per decision of this market";
  const reading = h("span", { class: "small tl-read", role: "status", "aria-live": "polite" }, sub);
  const nowMs0 = ctx.nowMs ?? Date.now();
  if (row?.hasBook && typeof row.venueBid === "number") venueSeen.set(rec.m, addVenueSample(venueSeen.get(rec.m) ?? [], { ms: nowMs0, price: row.venueBid, seed: row.seed }));
  const series = venueSeen.get(rec.m) ?? [];
  const base = { venueSeries: series.length ? series : undefined, seedLevels: seedLevelsOf(row), openedMs: ctx.openedMs ?? null, startMs: Date.parse(ctx.run.config?.rec.t ?? ""), mode: ctx.cfg.MODE, nowMs: ctx.nowMs ?? Date.now(), txUrl: (tx) => hashscanTx(ctx, tx), live: row?.hasStatus ? { bid: row.ourBid, ask: row.ourAsk } : {},
    crosshairMemo: xhMemo, onReading: (text) => { reading.replaceChildren(document.createTextNode(text || sub)); } };
  const tiles = groupMarkers(pts).length;
  const fresh = freshness(live && st.data ? liveNotes(st).map((n) => ({ ...n, label: n.label.replace(/ - could not reach the server$/, "") })) : [], { statusStale: Boolean(ctx.stale?.stale), lostServer: Boolean(st.error) });
  const holding = holdingLine(ctx.data?.status ?? null, ctx.run.config?.rec.cfg ?? null, rec.m);
  return h("section", { class: "sec tl", "aria-label": "Market timeline" },
    h("div", { class: "sec-head" }, h("h2", {}, `${row?.title ? ticker(row.title, rec.m) : shortMarket(rec.m)} timeline`), reading),
    h("div", { class: "scroll" },
      withClassName(timelineSvg(pts, row, null, ctx.selRec.seq, { ...base, depth: st.data ?? null }), "tl-wide"),
      withClassName(timelineSvg(pts, row, null, ctx.selRec.seq, { ...base, narrow: true, crosshairMemo: null, depth: st.data ?? null }), "tl-narrow")),
    holding ? holdingRow(holding) : null,
    fresh ? h("p", { class: `small tl-fresh ${fresh.ok ? "fresh-ok" : "fresh-warn"}`, "data-fresh": "1" }, fresh.text) : null,
    h("div", { class: "scroll day" },
      withClassName(dayStripSvg(pts, { nowMs: nowMs0, selSeq: ctx.selRec.seq }), "tl-wide"),
      withClassName(dayStripSvg(pts, { nowMs: nowMs0, selSeq: ctx.selRec.seq, narrow: true }), "tl-narrow")),
    dayLegend(),
    liveNote(st),
    h("p", { class: "note" }, `Tap the chart to read any moment. ${pts.length} record${pts.length === 1 ? "" : "s"} of this market, drawn as ${tiles} marker${tiles === 1 ? "" : "s"}. The time axis is to scale; the right edge is now.`),
    series.length ? h("p", { class: "note tl-rings-note tl-wide" }, `The purple rings are the best buy offers this page has read since ${utc(new Date(series[0].ms).toISOString()).slice(0, 5)} UTC. The records do not keep the venue's book, so there is nothing earlier to draw.`) : null);
}

// The decision feed: every market, newest first, flap word per row, HashScan per row, new rows marked, filters.
// What the "Account" filter holds: the records of kind `state` (the trading state going to HALTED, REDUCING or ACTIVE, with its cause tag). The records
// carry no allowance or balance event of their own; a balance problem shows only as a cause of a state change.
export const ACCOUNT_FILTER_TEXT = "Trading state: changes of the trading state (halted, reducing, active) and their cause";
export const FEED_FILTERS = [["all", "All"], ["reprice", "Reprice"], ["pull", "Pull"], ["refuse", "Refuse"], ["hold", "Hold"], ["state", "Trading state"]];
let feedFilter = "all";
let feedSeen = null; // newest seq the previous draw showed; a row above it is new
let feedNewAfter = null;

export function renderFeedFor(ctx) {
  const newest = feedRows(ctx).length ? feedRows(ctx)[feedRows(ctx).length - 1].seq : null;
  feedNewAfter = feedSeen;
  if (newest !== null) feedSeen = Math.max(feedSeen ?? 0, newest);
  return renderFeed(ctx, feedFilter);
}

// Decisions of every market plus the account-wide state records (HALTED, REDUCING, ACTIVE), in log order.
const feedRows = (ctx) => [...ctx.run.decisions, ...ctx.run.states].sort((a, b) => a.seq - b.seq);

export function renderFeed(ctx, filter = "all") {
  const all = feedRows(ctx).slice(-60).reverse();
  const shown = filter === "all" ? all : all.filter((x) => x.rec.k === filter);
  const section = h("section", { class: "sec", "aria-label": "Decision feed" });
  const bar = h("div", { class: "filters", role: "group", "aria-label": "Filter decisions" }, FEED_FILTERS.map(([id, text]) =>
    h("button", { type: "button", class: `btn ghost${id === filter ? " on" : ""}`, "data-filter": id, ...(id === "state" ? { title: ACCOUNT_FILTER_TEXT } : {}), "aria-pressed": id === filter ? "true" : "false",
      onclick: () => { feedFilter = id; section.replaceWith(renderFeed(ctx, id)); } }, text)));
  section.append(
    h("div", { class: "sec-head" }, h("h2", {}, "Decision feed"), h("span", { class: "small" }, `${shown.length} shown, newest first, all markets`)),
    bar,
    ...(filter === "state" ? [h("p", { class: "small", "data-filter-note": "1" }, ACCOUNT_FILTER_TEXT)] : []), // append() would print a null as the word "null"
    h("div", { class: "scroll" }, h("table", { class: "t" },
      h("thead", {}, h("tr", {}, ["Record", "Time UTC", "Market", "Decision", "Why", "HashScan"].map((c) => h("th", {}, c)))),
      h("tbody", {}, shown.map((x) => {
        const url = hashscanRecord(ctx, x.seq);
        const fresh = feedNewAfter !== null && x.seq > feedNewAfter;
        const isState = x.rec.k === "state";
        return h("tr", { "data-seq": String(x.seq), "data-kind": x.rec.k, class: fresh ? "fresh" : null },
          h("td", {}, h("a", { href: `#receipt=${x.seq}` }, `#${x.seq}`), fresh ? h("span", { class: "newtag" }, " new") : null),
          h("td", { class: "nw" }, fmtTime(x.rec.t)),
          isState ? h("td", {}, "account") : h("td", {}, ticker(ctx.rows.find((r) => r.market === x.rec.m)?.title, x.rec.m)),
          isState ? h("td", {}, flap(String(x.rec.to ?? "STATE").toUpperCase(), { size: "xs", accent: x.rec.to !== "ACTIVE", neutral: x.rec.to === "ACTIVE" }))
            : h("td", {}, flap(kindWord(x.rec.k), { size: "xs", accent: ACCENT_KINDS.has(x.rec.k), neutral: NEUTRAL_KINDS.has(x.rec.k) })),
          isState ? h("td", { class: "whycell" }, `Trading state ${x.rec.to ?? "changed"}${x.rec.cz ? `, cause: ${causeWord(x.rec.cz)}` : ""}${x.rec.why ? `. ${plainRefs(x.rec.why)}` : ""}`) : whyCell(ctx, x),
          h("td", {}, url ? link(url, "HashScan") : h("span", { class: "sub" }, "PAPER log")));
      })))));
  return section;
}

function ladderCard(ctx, row, auto) {
  const sel = ctx.selRec;
  const newest = ctx.run.decisions.filter((x) => x.rec.m === row.market).pop();
  const past = sel && sel.rec.m === row.market && newest?.seq !== sel.seq;
  let r = row, ours = false;
  if (past) {
    r = rowAtRecord(row, sel.rec);
    // our orders then: the record's own prices when it has them; else the orders the market's records show standing after that record (none when pulled)
    const standing = standingOrders(ctx, row.market, sel.seq, Date.parse(sel.rec.t));
    const bid = r.ourBid ?? standing.bid?.price ?? null, ask = r.ourAsk ?? standing.ask?.price ?? null;
    r = { ...r, ourBid: r.pulled ? null : bid, ourAsk: r.pulled ? null : ask };
    ours = r.ourBid !== null || r.ourAsk !== null;
  }
  return h("div", { class: `ladder${r.stale ? " stale" : ""}` },
    h("h3", {}, ticker(r.title, r.market), h("span", { class: "small" }, r.title ?? shortMarket(r.market)), r.pulled ? h("span", { class: "pulled-badge" }, "WITHDRAWN") : null,
      r.last ? h("span", { class: ACCENT_KINDS.has(r.last.rec.k) ? "accent" : "" }, kindWord(r.last.rec.k)) : null),
    r.stale ? h("p", { class: "small accent" }, `As of ${r.asOf ?? "unknown time"} UTC, not current`) : null,
    past ? h("p", { class: "small accent" }, `At record #${sel.seq}, ${fmtTime(sel.rec.t)} UTC. The book at that time was not recorded, so no other buyers or sellers are drawn. The fair price and its give or take are the record's${ours ? "; our orders are the ones the records show standing then" : ""}.`) : null,
    r.hasStatus || r.fair !== null ? ladderView(r, { auto, wide: auto, nowMs: ctx.nowMs ?? Date.now() }) : h("p", { class: "small" }, "No price data for this market yet."));
}

// One card per market: what the venue and we quote, the fair price, the rule read with its references, the last decision.
// Every line is a field of /status or of the market's last decision record; a missing one reads "none".
function marketCard(ctx, row) {
  const last = row.last;
  const rec = last?.rec ?? null;
  const side = (v) => (typeof v === "number" ? cents(v) : "none");
  const names = (list) => (Array.isArray(list) && list.length ? list.map(refHeading).join("; ") : "none");
  const rule = rec?.mc ? [rec.mc, h("span", { class: "sub" }, `Used: ${names(rec.ref)}. Rejected: ${names(rec.rj)}.`)] : "none in the last record";
  return h("article", { class: "mkt-card", "aria-label": `Market ${ticker(row.title, row.market)}` },
    ladderCard(ctx, row, false),
    h("dl", { class: "kv" },
      field("Prism best buy offer", side(row.venueBid), row.seed ? "Seed" : null), field("Prism best sell offer", side(row.venueAsk)),
      field("Our bid", side(row.ourBid)), field("Our ask", side(row.ourAsk)),
      field("Fair price", typeof row.fair === "number" ? cents(row.fair) : "none", typeof row.u === "number" ? `give or take ${cents(row.u)}` : null),
      field("Rule read", ...(Array.isArray(rule) ? rule : [rule])),
      field("Decision", last ? headline(rec) : "none", last ? `${fmtTime(rec.t)} UTC` : null, last ? h("a", { href: `#receipt=${last.seq}` }, `#${last.seq}`) : null)));
}

export function renderLadders(ctx) {
  return h("section", { class: "sec", "aria-label": "Markets" },
    h("div", { class: "sec-head" }, h("h2", {}, "Markets"), h("span", { class: "small" }, "one card per market")),
    h("div", { class: "mkt-cards" }, ctx.rows.length ? ctx.rows.map((row) => marketCard(ctx, row)) : h("p", { class: "small" }, "No market yet.")));
}

// All decisions of the run, newest first, across markets (the Receipts view).
// A click on a Receipts row opens THAT record: the seq is bound when the row is drawn, never read from the row's place in the list.
// (Rows redraw every poll; a click that lands on a new row still opens the record the row shows.) A click on the link itself is left alone.
function openReceipt(seq, e) {
  const t = e?.target;
  if (t?.tag === "a" || t?.tagName === "A" || t?.closest?.("a, details, summary")) return;
  globalThis.location.hash = `#receipt=${seq}`;
}

// A list row's Why: the plain sentence (as the selected decision shows), a cancel note, one Hedge line when the record stores a Hedge clause,
// and the record's own text behind a closed disclosure. Every number comes from the record (or the previous record of the market).
function whyCell(ctx, x) {
  const rec = x.rec;
  const full = ctx.rows.find((r) => r.market === rec.m)?.title ?? null;
  const title = full ? shortLine(full) : null; // the market column names the market in full; the sentence says it once, short
  const act = orderAction(rec);
  const hedge = hedgeLine(rec);
  return h("td", { class: "whycell" },
    h("span", { class: "plain-why" }, whySentence(rec, title, prevRec(ctx, x), { raw: false })),
    act.kind === "cancel" ? h("span", { class: "plain-why" }, ` ${act.line[0].toUpperCase()}${act.line.slice(1)}.`) : null,
    hedge ? h("span", { class: "plain-hedge small" }, ` ${hedge}`) : null,
    // a click inside the disclosure (summary, select, copy) must not reach the row
    rec.why ? h("details", { class: "rec-text", "data-key": `why:${x.seq}`, onclick: (e) => e.stopPropagation?.() }, h("summary", { class: "small" }, "record text"), h("span", { class: "small mono" }, String(rec.why))) : null);
}

export function renderReceiptsList(ctx) {
  const only = ctx.receiptsMarket ?? null; // #receipts=<market>: that market's records only
  const all = ctx.run.decisions.filter((x) => only === null || x.rec.m === only).slice(-60).reverse();
  const tk = only !== null ? ticker(ctx.rows.find((r) => r.market === only)?.title, only) : null;
  return h("section", { class: "sec", "aria-label": "Receipts" },
    h("div", { class: "sec-head" }, h("h2", {}, tk ? `Receipts \u00b7 ${tk}` : "Receipts"),
      h("span", { class: "small" }, `${all.length} newest decisions of ${tk ? "this market" : "this run"}`, tk ? [" \u00b7 ", h("a", { href: "#receipts" }, "all markets")] : null)),
    h("div", { class: "scroll" }, h("table", { class: "t" },
      h("thead", {}, h("tr", {}, ["Record", "Time UTC", "Market", "Decision", "Code", "Why"].map((c) => h("th", { class: c === "Code" ? "codecol" : null }, c)))),
      h("tbody", {}, all.map((x) => h("tr", { "data-seq": x.seq, class: "rc-row", onclick: (e) => openReceipt(x.seq, e) }, h("td", {}, h("a", { href: `#receipt=${x.seq}` }, `#${x.seq}`)), h("td", { class: "nw" }, fmtTime(x.rec.t)),
        h("td", {}, ticker(ctx.rows.find((r) => r.market === x.rec.m)?.title, x.rec.m)),
        h("td", { class: ACCENT_KINDS.has(x.rec.k) ? "accent" : "" }, headline(x.rec)), h("td", { class: "mono codecol" }, x.rec.code ?? ""), whyCell(ctx, x)))))));
}

const PMARK = { passed: "\u2713", skipped: "\u25cb", held: "\u258c", tripped: "\u2715", stopped: "\u2715", notreached: "\u00b7" };
const PWORD = { passed: "passed", skipped: "skipped", held: "held here", tripped: "tripped", stopped: "stopped here", notreached: "not reached" };

// GET /rules/<market> rows, held per market so a redraw shows the last answer at once; one fetch per market at a time, refreshed
// when the held answer is older than RULES_TTL_MS. A failed read is held as null (the lines fall back to the record's clause).
const RULES_TTL_MS = 15_000;
const rulesCache = new Map();
export function resetRulesCache() { rulesCache.clear(); }
function rulesFor(ctx, market, onRows) {
  const hit = rulesCache.get(market);
  if (hit) onRows(hit.rows);
  if (hit?.pending) { hit.waiters.push(onRows); return; } // a redraw while the answer is on its way: the new block waits too
  if (hit && Date.now() - hit.at < RULES_TTL_MS) return;
  const entry = hit ?? { rows: null, at: 0, pending: false, waiters: [] };
  entry.pending = true;
  entry.waiters = [onRows];
  rulesCache.set(market, entry);
  const fetchFn = ctx.fetchFn ?? ((u) => globalThis.fetch(u));
  const base = (ctx.cfg?.API_BASE_URL ?? "").replace(/\/+$/, "");
  void (async () => {
    try {
      const res = await fetchFn(`${base}/rules/${encodeURIComponent(market)}`);
      entry.rows = res.ok ? await res.json() : null;
    } catch { entry.rows = null; }
    entry.at = Date.now();
    entry.pending = false;
    const waiting = entry.waiters;
    entry.waiters = [];
    for (const w of waiting) w(entry.rows);
  })();
}

// Step 1 of the pipeline says how the AI read the rules, in plain lines from the stored read (R98 data; see aiReadLines).
function aiReadBlock(ctx, rec) {
  const box = h("div", { class: "ai-read", "data-ai-read": "1", "aria-label": "Step 1, how the rules were read" });
  if (!rec.m) return box;
  const draw = (rows) => {
    const lines = aiReadLines(rec, rows);
    box.replaceChildren(...lines.map((l) => h("p", {}, h("span", { class: "ai-lbl" }, l.label), l.text)));
  };
  rulesFor(ctx, rec.m, draw);
  return box;
}

// The decision pipeline: seven steps, each with its result, status and LLM or code tag (1.4 #3).
export function pipelineBlock(rec, seq, ctx = null) {
  const pipe = pipelineFor(rec, seq, ctx?.cfg?.MODE);
  return h("div", {}, h("div", { class: "label" }, h("span", {}, "Steps"), h("span", {}, "AI: ran on the language model. Code: fixed rules.")),
    h("div", { class: "pipe" }, pipe.map((c, i) => h("div", { class: c.status },
      h("span", { class: "st" }, `${i + 1} ${c.step}`), h("span", { class: "res" }, c.result),
      h("span", { class: "stat" }, `${PMARK[c.status]} ${PWORD[c.status]}`), h("span", { class: "tg" }, c.tag)))),
    ctx ? aiReadBlock(ctx, rec) : null);
}
