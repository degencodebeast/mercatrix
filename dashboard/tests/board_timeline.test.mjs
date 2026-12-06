// Ticket 25 item 2 (D2): the timeline is spaced by time to a NOW edge, shows only this market, word markers, our orders as
// labelled lines with age, ghosts after Reprice and Pull, a fair price tag. Real record data only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, walk, textOf } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const C = await import("../js/charts.mjs");

const T0 = Date.parse("2026-12-05T14:00:00Z");
const iso = (s) => new Date(T0 + s * 1000).toISOString().replace(".000", "");
const pt = (seq, sec, kind, o = {}) => ({ seq, t: iso(sec), kind, ...o });
const texts = (svg) => { const out = []; walk(svg, (n) => { if (n.tag === "text") out.push(textOf(n)); if (n.tag === "a" && n.attrs["data-word"]) out.push(n.attrs["data-word"]); }); return out; }; // a tile's words are its flap letters and plain text: data-word holds them as one

test("25-i2: a market timeline holds only that market's records; a state record without a market is not on it", () => {
  const d = [{ seq: 2, rec: { k: "quote", m: "A", t: iso(0) } }, { seq: 4, rec: { k: "quote", m: "B", t: iso(5) } }];
  const s = [{ seq: 3, rec: { k: "state", cz: "stale_ref", to: "REDUCING", t: iso(2) } }, { seq: 5, rec: { k: "state", m: "A", cz: "x", to: "HALTED", t: iso(6) } }];
  assert.deepEqual(M.timelinePoints(d, s, "A").map((p) => p.seq), [2, 5]);
  assert.deepEqual(M.timelinePoints(d, s, "B").map((p) => p.seq), [4]);
});

test("25-i2: ageText", () => {
  assert.equal(M.ageText(40_000), "40s");
  assert.equal(M.ageText(4 * 60_000 + 20_000), "4m");
  assert.equal(M.ageText(2 * 3600_000 + 60_000), "2h");
});

test("25-i2: orderLines: standing bid with its age and reprice count, ghost after a reprice, ghost after a pull", () => {
  const pts = [pt(1, 0, "quote", { b: 25, a: 31 }), pt(2, 60, "reprice", { b: 28, a: 31, tx: "0.0.1@9.9" }), pt(3, 120, "pull", { tx: "0.0.1@9.10" })];
  const o = M.orderLines(pts, T0 + 180_000, {});
  assert.deepEqual(o.bid.ghosts.map((g) => [g.kind, g.price, g.dir, g.delta]), [["moved", 25, "up", 3], ["pulled", 28, undefined, undefined]]);
  assert.equal(o.bid.ghosts[0].tx, "0.0.1@9.9");
  assert.equal(o.bid.standing, null); // pulled: nothing stands
  const live = M.orderLines(pts.slice(0, 2), T0 + 240_000, {});
  assert.deepEqual([live.bid.standing.price, live.bid.standing.repriced, live.bid.standing.sinceMs], [28, 1, T0 + 60_000]);
  assert.equal(live.ask.standing.price, 31);
  assert.equal(live.ask.standing.sinceMs, T0); // the ask never moved: it stands since the first quote
});

test("25-i2: a side that status says is gone does not stand to NOW", () => {
  const o = M.orderLines([pt(1, 0, "quote", { b: 25, a: 31 })], T0 + 600_000, { bid: null, ask: 3100 });
  assert.equal(o.bid.standing, null);
  assert.ok(o.ask.standing);
});

const pts3 = [pt(2, 0, "quote", { f: 40, u: 2, b: 38, a: 42 }), pt(3, 60, "reprice", { f: 45, u: 2, b: 43, a: 47, tx: "0.0.1@9.9", ref: ["deribit:X"], rj: ["polymarket:Y"] }), pt(4, 540, "hold", { f: 45, u: 2 })];
const svgOf = (extra = {}) => C.timelineSvg(pts3, { venueBid: 30, venueAsk: 60 }, null, 3, { nowMs: T0 + 600_000, txUrl: (t) => `https://h/${t}`, ...extra });
const markerX = (svg, seq) => { let x = null; walk(svg, (n) => { if (n.tag === "a" && n.attrs["aria-label"]?.includes(`#${seq}`) && x === null) x = Number(n.attrs["data-cx"]); }); return x; }; // the tile's time position (its drop line lies behind the tiles, outside the anchor)

test("25-i2: markers are spaced by time, up to a NOW edge", () => {
  const svg = svgOf();
  const x2 = markerX(svg, 2), x3 = markerX(svg, 3), x4 = markerX(svg, 4);
  assert.ok(Math.abs((x4 - x3) / (x3 - x2) - 8) < 0.05, `gaps ${x3 - x2} and ${x4 - x3}`);
  assert.ok(texts(svg).some((t) => /^NOW/.test(t)));
  let edge = false;
  walk(svg, (n) => { if (n.tag === "line" && n.attrs["data-now"]) edge = Number(n.attrs.x1) === 800; });
  assert.ok(edge, "a NOW edge line at the right end");
});

test("25-i2: markers carry the word and the seq", () => {
  const t = texts(svgOf());
  assert.ok(t.includes("REPRICE #3"));
  assert.ok(t.includes("QUOTE #2"));
});

test("25-i2: our orders are labelled lines with their age; the fair price has a tag at the right edge", () => {
  const t = texts(svgOf());
  assert.ok(t.includes("OUR BID 43c") && t.includes("OUR ASK 47c") && t.filter((x) => x === "9m").length === 2, t.join("|"));
  assert.ok(t.some((x) => x.startsWith("FAIR 45c")));
});

test("25-i2: ghost after a reprice names the move and links the cancel", () => {
  const svg = svgOf();
  assert.ok(texts(svg).some((x) => x.startsWith("MOVED ↑ 5c")));
  const hrefs = [];
  walk(svg, (n) => { if (n.tag === "a" && n.attrs.href?.startsWith("https://h/")) hrefs.push(n.attrs.href); });
  assert.ok(hrefs.includes("https://h/0.0.1@9.9"));
});

test("25-i2: hover on the fair line lists its sources and rejected references", () => {
  const svg = svgOf();
  let title = null;
  walk(svg, (n) => { if (n.tag === "polyline" && n.attrs["data-fair"]) walk(n, (m) => { if (m.tag === "title") title = textOf(m); }); });
  assert.match(title, /Used: deribit:X/);
  assert.match(title, /Rejected: polymarket:Y/);
});

test("25-i2: hover on our order says how long it stood, how often it was repriced and the record", () => {
  let title = null;
  walk(svgOf(), (n) => { if (n.tag === "g" && n.attrs["data-order"] === "bid") walk(n, (m) => { if (m.tag === "title") title = textOf(m); }); });
  assert.match(title, /standing 9 min/);
  assert.match(title, /repriced 1×/);
  assert.match(title, /record #3/);
  assert.doesNotMatch(title, /HCS/);
  let live = null;
  walk(svgOf({ mode: "LIVE" }), (n) => { if (n.tag === "g" && n.attrs["data-order"] === "bid") walk(n, (m) => { if (m.tag === "title") live = textOf(m); }); });
  assert.match(live, /HCS #3/);
});
