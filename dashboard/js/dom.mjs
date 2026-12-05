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

const SVGNS = "http://www.w3.org/2000/svg";
export function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, String(v));
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}

// A word of flap tiles. The whole word is the accessible name; the tiles are decoration.
export function flap(word, { size = "m", accent = false } = {}) {
  const text = String(word);
  const el = h("span", { class: `flap ${size}${accent ? " acc" : ""}`, role: "img", "aria-label": text });
  for (const ch of text) el.append(h("span", { class: ch === " " ? "tile" : "tile", "aria-hidden": "true" }, ch === " " ? " " : ch));
  return el;
}

export function link(href, text, attrs = {}) {
  const external = /^https?:/.test(href);
  return h("a", { href, ...(external ? { target: "_blank", rel: "noopener" } : {}), ...attrs }, text);
}

export const utc = (iso) => (iso ? String(iso).replace("T", " ").replace(/Z$/, "").slice(11, 19) : "");
