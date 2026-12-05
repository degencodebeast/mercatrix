// Ticket 26: the live market layer on the board. Real data from GET /live/<market> only; nothing invented.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, walk, textOf } from "./helpers.mjs";

installFakeDom();
const L = await import("../js/live.mjs");
const C = await import("../js/charts.mjs");

const cfg = { API_BASE_URL: "https://api.example/" };
const ok = (data) => ({ ok: true, status: 200, json: async () => data });
const SNAP = {
  market: "m1", now: "2026-12-05T09:00:04+00:00",
  book: { bids: [[52, 45.8], [46, 39.1], [10, 100]], asks: [[55, 52.4], [60, 62.5], [97.5, 400]],
    source: { name: "Prism order book", state: "ok", read_age_s: 4, label: "read 4 s ago" } },
  refs: [{ name: "Deribit (options)", yes_cents: 52, state: "ok", read_age_s: 8, label: "read 8 s ago" },
    { name: "HBAR price model", yes_cents: 40.5, state: "stale", read_age_s: 41, label: "stale, last read 41 s ago" }],
  fair: { fair: 0.61, u: 0.03, status_at: "2026-12-05T09:00:00+00:00" },
};
const texts = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "text") out.push(textOf(n)); }); return out; };

test("26: fetchLive reads GET /live/<market> once and never throws", async () => {
  const urls = [];
  const r = await L.fetchLive(cfg, async (u) => { urls.push(u); return ok(SNAP); }, "m1");
  assert.deepEqual(urls, ["https://api.example/live/m1"]);
  assert.equal(r.ok, true);
  const nf = await L.fetchLive(cfg, async () => ({ ok: false, status: 404, json: async () => ({}) }), "m1");
  assert.deepEqual([nf.ok, nf.status], [false, 404]);
  const bad = await L.fetchLive(cfg, async () => { throw new Error("boom"); }, "m1");
  assert.equal(bad.ok, false);
  assert.match(bad.error, /boom/);
});

test("26: the market id is encoded in the URL", () => {
  assert.equal(L.liveUrl(cfg, "a/b"), "https://api.example/live/a%2Fb");
});

test("26: source notes carry each source's name, its value in cents (reference YES probability) and its read age, and say stale in words", () => {
  const notes = L.liveNotes({ data: SNAP, error: null });
  assert.deepEqual(notes.map((n) => `${n.name}: ${n.label}`), [
    "Prism order book: read 4 s ago", "Deribit (options) 52c: read 8 s ago", "HBAR price model 40.5c: stale, last read 41 s ago"]);
  const lost = L.liveNotes({ data: SNAP, error: "HTTP 500", errorAtMs: 1000 });
  assert.match(lost[0].label, /could not reach the server/);
  assert.deepEqual(L.liveNotes({ data: null, error: null }), []);
});

test("26: the poller: reduced motion draws one still frame, no timer", async () => {
  let fetches = 0, timers = 0;
  const live = L.createLive({ cfg, fetchFn: async () => { fetches++; return ok(SNAP); }, reduced: true, onChange: () => {}, setIntervalFn: () => { timers++; return 1; }, clearIntervalFn: () => {} });
  await live.watch("m1");
  assert.deepEqual([fetches, timers], [1, 0]);
  assert.equal(live.state().data.book.bids[0][0], 52);
  assert.equal(live.state().still, true);
});

test("26: the poller: normal motion polls on a timer, and a failed read keeps the last good frame with an error", async () => {
  let n = 0, tick = null, changed = 0;
  const fetchFn = async () => { n++; return n === 1 ? ok(SNAP) : { ok: false, status: 500, json: async () => ({}) }; };
  const live = L.createLive({ cfg, fetchFn, reduced: false, onChange: () => { changed++; }, setIntervalFn: (f) => { tick = f; return 7; }, clearIntervalFn: () => {} });
  await live.watch("m1");
  assert.ok(tick, "a timer runs");
  await tick();
  assert.equal(live.state().data.book.asks[0][0], 55); // the held read, never a made-up one
  assert.match(live.state().error, /500/);
  assert.ok(changed >= 2);
});

test("26: a 404 means no live layer for this market: no data, no depth", async () => {
  const live = L.createLive({ cfg, fetchFn: async () => ({ ok: false, status: 404, json: async () => ({}) }), reduced: true, onChange: () => {} });
  await live.watch("m1");
  assert.equal(live.state().data, null);
  assert.equal(live.state().unavailable, true);
});

test("26: another market resets the held frame", async () => {
  const live = L.createLive({ cfg, fetchFn: async () => ok(SNAP), reduced: true, onChange: () => {} });
  await live.watch("m1");
  const p = live.watch("m2");
  assert.equal(live.state().data, null);
  await p;
});

const pt = (seq, sec, kind, o = {}) => ({ seq, t: new Date(Date.parse("2026-12-05T09:00:00Z") + sec * 1000).toISOString(), kind, ...o });
const pts = [pt(2, 0, "quote", { f: 40, u: 2, b: 38, a: 42 }), pt(3, 60, "reprice", { f: 45, u: 2, b: 43, a: 47 })];
const draw = (opts = {}) => C.timelineSvg(pts, { venueBid: 52, venueAsk: 55 }, null, 3, { nowMs: Date.parse("2026-12-05T09:05:00Z"), ...opts });

test("26: depth is drawn on the side as bids and asks, only levels on the price scale, with a count of those off it", () => {
  const svg = draw({ depth: SNAP });
  const bars = { bid: 0, ask: 0 };
  walk(svg, (n) => { if (n.tag === "rect" && n.attrs["data-depth"]) bars[n.attrs["data-depth"]]++; });
  assert.ok(bars.bid >= 1 && bars.ask >= 1, JSON.stringify(bars));
  assert.ok(bars.bid + bars.ask < 6, "the 10c and 97.5c levels are off the scale and are not drawn");
  assert.ok(texts(svg).some((t) => /levels? off the scale/.test(t)), texts(svg).join("|"));
});

test("26: no live data means no depth group at all", () => {
  let any = false;
  walk(draw(), (n) => { if (n.attrs?.["data-depth"]) any = true; });
  assert.equal(any, false);
  walk(draw({ depth: { ...SNAP, book: { ...SNAP.book, bids: [], asks: [] } } }), (n) => { if (n.tag === "rect" && n.attrs?.["data-depth"]) any = true; });
  assert.equal(any, false);
});

test("26: the live fair at NOW is a lone point after a long gap, never a line from an old record", () => {
  const svg = draw({ depth: SNAP });
  assert.ok(texts(svg).some((t) => t.startsWith("FAIR 61c")), texts(svg).join("|"));
  let dot = null, lastX = null;
  walk(svg, (n) => { if (n.tag === "circle" && n.attrs["data-fair-now"]) dot = n; if (n.tag === "polyline" && n.attrs["data-fair"]) lastX = Number(n.attrs.points.split(" ").at(-1).split(",")[0]); });
  assert.equal(Number(dot.attrs.cx), 800);
  assert.ok(lastX < 800, "the record line stops at its last record");
});

test("26: the live fair joins the line from the last record that has an f when that record is within one tick", () => {
  const near = [pt(2, 0, "quote", { f: 40, u: 2 }), pt(3, 295, "hold", { f: 45, u: 2 })];
  const svg = C.timelineSvg(near, {}, null, 3, { nowMs: Date.parse("2026-12-05T09:05:00Z"), depth: SNAP });
  let lastX = null;
  walk(svg, (n) => { if (n.tag === "polyline" && n.attrs["data-fair"]) lastX = Number(n.attrs.points.split(" ").at(-1).split(",")[0]); });
  assert.equal(lastX, 800);
});

// records [quote f=40, hold with no f, quote f=45], one tick apart: the line has a gap at the hold, never a 0
const tick = (n) => new Date(Date.parse("2026-12-05T09:00:00Z") + n * 10_000).toISOString();
test("26: a record with no fair price is a gap in the fair line, never 0 and never an interpolation across it", () => {
  const p3 = [{ seq: 1, t: tick(0), kind: "quote", f: 40, u: 2 }, { seq: 2, t: tick(1), kind: "hold" }, { seq: 3, t: tick(2), kind: "quote", f: 45, u: 2 }];
  const svg = C.timelineSvg(p3, {}, null, null, { nowMs: Date.parse(tick(2)) + 3000 });
  const segs = [], dots = [];
  walk(svg, (n) => {
    if (n.tag === "polyline" && n.attrs["data-fair"]) segs.push(n.attrs.points.split(" ").map((q) => q.split(",").map(Number)));
    if (n.tag === "circle" && Number(n.attrs.r) === 2.5) dots.push(Number(n.attrs.cy));
  });
  assert.equal(segs.length, 2, "two segments, a gap at the hold");
  assert.equal(dots.length, 2, "one dot per record that has an f");
  const ys = new Set(dots);
  for (const seg of segs) for (const [, y] of seg) assert.ok(ys.has(y), `a point at y=${y} is not at a real f (${[...ys]})`);
  assert.ok(Math.min(...dots) < Math.max(...dots));
});

test("26: no depth: the edge labels stay where they were (viewBox 1000 wide)", () => {
  assert.match(draw().attrs.viewBox, /^0 0 1000 /);
  assert.match(draw({ depth: SNAP }).attrs.viewBox, /^0 0 1100 /);
});
