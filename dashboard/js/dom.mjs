import { FLAP_TURN_MS } from "./tokens.mjs";

// Tiny DOM helpers. Text goes in with textContent only: records hold venue text and LLM output.
export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

// The two header tags as boxed pills (the design). The text between them is read as "EXPERIMENTAL · NOT_PROVEN_EDGE" (the exact tokens) by readers and tests.
export const TOKENS = "EXPERIMENTAL \u00b7 NOT_PROVEN_EDGE";
export function tokenPills() {
  const [a, b] = TOKENS.split(" \u00b7 ");
  return h("span", { class: "tags" }, h("span", { class: "tag outline" }, a), h("span", { class: "sr-only" }, " \u00b7 "), h("span", { class: "tag outline" }, b));
}

const SVGNS = "http://www.w3.org/2000/svg";
export function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, String(v));
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}

// --- flap tiles ---------------------------------------------------------------------------------------------
// A changed value turns the changed tiles: top half then bottom half, FLAP_TURN_MS per tile. Only the tile moves
// (CSS transform); no colour changes. Under prefers-reduced-motion the new value shows at once.

let schedule = (fn, ms) => setTimeout(fn, ms);
export function setFlapScheduler(fn) { schedule = fn; }
const memory = new Map();
export function resetFlapMemory() { memory.clear(); }
const reducedMotion = () => Boolean(globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);

export function planFlap(prev, next, { reduced = reducedMotion(), ms = FLAP_TURN_MS } = {}) {
  const a = [...String(prev ?? "")];
  const b = [...String(next)];
  const changed = [];
  for (let i = 0; i < b.length; i++) if ((a[i] ?? " ") !== b[i]) changed.push({ i, from: a[i] ?? " ", to: b[i] });
  return { animate: !reduced && changed.length > 0 && prev !== undefined && prev !== null, ms, changed };
}

// A word of flap tiles. The whole word is the accessible name; the tiles are decoration. With a `key`, the last word
// shown under that key is remembered, and a change turns the changed tiles.
export function flap(word, { size = "m", accent = false, neutral = false, key = null } = {}) {
  const text = String(word);
  const el = h("span", { class: `flap ${size}${accent ? " acc" : ""}${neutral ? " neutral" : ""}`, role: "img", "aria-label": text });
  const prev = key === null ? undefined : memory.get(key);
  const plan = prev === undefined ? { animate: false, changed: [] } : planFlap(prev, text);
  const turning = new Map(plan.animate ? plan.changed.map((c) => [c.i, c]) : []);
  const show = (ch) => (ch === " " ? "\u00a0" : ch);
  [...text].forEach((ch, i) => {
    const t = turning.get(i);
    const node = document.createTextNode(show(t ? t.from : ch));
    const tile = h("span", { class: t ? "tile turn" : "tile", "aria-hidden": "true" });
    tile.append(node);
    el.append(tile);
    if (t) {
      schedule(() => { node.data = show(ch); }, FLAP_TURN_MS / 2); // the new character lands at the half turn
      schedule(() => { tile.className = "tile"; }, FLAP_TURN_MS);
    }
  });
  if (key !== null) memory.set(key, text);
  return el;
}

// The HCS counter: the count as flap digits under one key, so a new record turns the changed digit (R2).
export function counterFlap(count, size = "s") {
  return flap(count === null || count === undefined ? "unavailable" : String(count), { size, key: "counter" });
}

export function link(href, text, attrs = {}) {
  const external = /^https?:/.test(href);
  return h("a", { href, ...(external ? { target: "_blank", rel: "noopener" } : {}), ...attrs }, text);
}

export const utc = (iso) => (iso ? String(iso).replace("T", " ").replace(/Z$/, "").slice(11, 19) : "");

// Run a redraw of `root` and re-open the details elements that were open before it. A details element with a
// data-key (a record seq, or "more") is matched by that key, so a new newest row cannot shift the open state to
// the wrong row. An element without a key falls back to its position.
export async function keepOpen(root, redraw) {
  const idOf = (d) => d.getAttribute?.("data-key") ?? d.attrs?.["data-key"] ?? null;
  const all = () => [...root.querySelectorAll("details")];
  const open = new Set(root.querySelectorAll("details[open]"));
  const was = all().map((d, i) => ({ key: idOf(d), open: open.has(d) }));
  const openKeys = new Set(was.filter((w) => w.key !== null && w.open).map((w) => w.key));
  await redraw();
  all().forEach((d, i) => {
    const key = idOf(d);
    if (key !== null ? openKeys.has(key) : was[i]?.key === null && was[i].open) d.setAttribute("open", "");
  });
}

// Keep open details and the scroll position only across a poll redraw of the same view; a view change starts closed, at the top.
export async function redrawKeeping(root, redraw, sameView) {
  if (!sameView) return redraw();
  const y = globalThis.window?.scrollY ?? 0; // emptying the page resets the scroll to the top: put it back
  // Anchor: the first record row in view (data-seq). New records on top push it down; scroll by the shift so the reader keeps the same row.
  const rowKey = (el) => el.getAttribute?.("data-seq") ?? el.attrs?.["data-seq"] ?? null;
  // At the very top (scrollY 0) there is no anchor: the reader wants the newest rows, so new records on top stay in view.
  const seen = y === 0 ? null : [...(root.querySelectorAll?.("[data-seq]") ?? [])].find((el) => (el.getBoundingClientRect?.().top ?? -1) >= 0);
  const anchor = seen ? { key: rowKey(seen), top: seen.getBoundingClientRect().top } : null;
  await keepOpen(root, redraw);
  const now = anchor ? [...root.querySelectorAll("[data-seq]")].find((el) => rowKey(el) === anchor.key) : null;
  if (now) {
    const shift = now.getBoundingClientRect().top - anchor.top;
    if (shift !== 0) globalThis.window.scrollBy(0, shift);
  } else if (y > 0) globalThis.window.scrollTo(0, y);
}

// The timeline keeps its drawn width and scrolls inside its box at 390 px: after a draw, show the NOW edge (the right end).
export function scrollToNow(root) {
  for (const box of root.querySelectorAll(".tl .scroll")) box.scrollLeft = box.scrollWidth;
}
