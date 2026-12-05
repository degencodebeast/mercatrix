// The poll and re-check loop, with no DOM. refresh(): one poll in flight at a time, released in `finally`.
// tick(): re-renders only when what the board must say has changed (stale, or the starting warning), so a hung
// fetch can never leave the last live state on screen (F1).
import { loadAll, createCache } from "./data.mjs";
import { staleness, pulse } from "./model.mjs";

export function createController({ cfg, fetchFn, render, now = Date.now, load = loadAll, cache = createCache(), timeoutMs, startedAt = () => now() }) {
  let data = null;
  let polling = false;
  let lastKey = null;

  const keyOf = (d, at) => {
    const st = d.status ? staleness(d.status, at) : { stale: false };
    const p = pulse(d.starting ? { state: "starting" } : d.status, startedAt(d), at);
    return `${st.stale}|${p.kind}`;
  };
  const draw = () => { lastKey = keyOf(data, now()); render(data, now()); };

  return {
    get data() { return data; },
    async refresh() {
      if (polling) return false;
      polling = true;
      try {
        data = await load(cfg, fetchFn, cache, timeoutMs === undefined ? undefined : { timeoutMs });
      } catch (e) {
        data = { mode: cfg.MODE, rows: [], status: null, starting: false, errors: [String(e.message ?? e)], truncated: false, behind: false };
      } finally {
        polling = false;
      }
      draw();
      return true;
    },
    tick() {
      if (data && keyOf(data, now()) !== lastKey) draw();
    },
    redraw() { if (data) draw(); },
  };
}
