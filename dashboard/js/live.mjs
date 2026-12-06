// The live market layer of the board (ticket 26). One read of GET /live/<market> from our own web role: the server holds
// the one shared cache of the public Prism book and the reference prices. This page never calls those hosts itself.
// A failed read keeps the last good frame and says so; a 404 means there is no live layer for this market.
import { withTimeout } from "./data.mjs";

export const LIVE_POLL_MS = 5_000; // the server's book cache is 5 s: a faster poll would only read the same copy
export const LIVE_TIMEOUT_MS = 8_000;

export const liveUrl = (cfg, market) => `${(cfg.API_BASE_URL ?? "").replace(/\/+$/, "")}/live/${encodeURIComponent(market)}`;

export async function fetchLive(cfg, rawFetch, market, timeoutMs = LIVE_TIMEOUT_MS) {
  try {
    const res = await withTimeout(rawFetch, timeoutMs)(liveUrl(cfg, market));
    if (!res.ok) return { ok: false, status: res.status, error: `HTTP ${res.status}` };
    return { ok: true, data: await res.json() };
  } catch (e) {
    return { ok: false, status: null, error: String(e?.message ?? e) };
  }
}

// One line per source: its name and the age of OUR read, as the server labelled it. If this page lost the server, the
// held frame says so instead of looking live.
export function liveNotes({ data, error }) {
  if (!data) return [];
  const rows = [data.book?.source, ...(data.refs ?? [])].filter(Boolean);
  const named = (r) => (typeof r.yes_cents === "number" ? `${r.name} ${+r.yes_cents.toFixed(1)}c` : r.name); // a reference is shown as its YES price in cents, the same axis as fair and the book
  return rows.map((r) => ({ name: named(r), state: r.state, label: error ? `${r.label} - could not reach the server` : r.label }));
}

// The freshness of every price the timeline draws: { ok, text } or null when there is nothing to read. Fresh: every source is `ok` and the agent's status
// is current. Otherwise each source that is not, by name with its own label, and the status when it is stale. A page that lost the server says so.
export function freshness(notes, { statusStale = false, lostServer = false } = {}) {
  if (!notes.length && !statusStale) return null;
  if (lostServer) return { ok: false, text: "Not up to date: this page could not reach the server, so the prices below are the last ones it read" };
  const bad = [...notes.filter((n) => n.state !== "ok").map((n) => `${n.name} (${n.label})`), ...(statusStale ? ["the agent's status"] : [])];
  return bad.length ? { ok: false, text: `Not up to date: ${bad.join("; ")}` } : { ok: true, text: "All prices up to date" };
}

export function createLive({ cfg, fetchFn, reduced, onChange, setIntervalFn = setInterval, clearIntervalFn = clearInterval }) {
  let market = null;
  let timer = null;
  let st = { data: null, error: null, unavailable: false, still: Boolean(reduced) };

  const read = async (m) => {
    const r = await fetchLive(cfg, fetchFn, m);
    if (m !== market) return; // the page moved to another market while we waited
    if (r.ok) st = { ...st, data: r.data, error: null, unavailable: false };
    else if (r.status === 404) st = { ...st, data: null, error: null, unavailable: true };
    else st = { ...st, error: r.error };
    onChange();
  };

  return {
    state: () => st,
    async watch(m) {
      if (m === market) return;
      market = m;
      st = { data: null, error: null, unavailable: false, still: Boolean(reduced) };
      if (timer !== null) { clearIntervalFn(timer); timer = null; }
      if (m === null) return;
      const first = read(m);
      if (!reduced) timer = setIntervalFn(() => read(market), LIVE_POLL_MS); // reduced motion: one still frame, no timer
      await first;
    },
    stop() { market = null; if (timer !== null) { clearIntervalFn(timer); timer = null; } },
  };
}
