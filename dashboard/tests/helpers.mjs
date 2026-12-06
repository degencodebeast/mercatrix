// Shared test helpers: a fake mirror node that serves N messages and counts calls, and a tiny fake DOM.
export const b64 = (obj) => Buffer.from(typeof obj === "string" ? obj : JSON.stringify(obj)).toString("base64");

export function fakeMirror(total, topic = "0.0.99", special = {}) {
  const calls = [];
  let n = total;
  const msg = (seq) => ({ sequence_number: seq, consensus_timestamp: `${seq}.0`, message: b64(special[seq] ?? { k: "hold", ri: "r1", t: "2026-12-05T14:00:00Z", m: "mkt", n: seq }) });
  const fetchFn = async (url) => {
    calls.push(url);
    const u = new URL(url);
    const one = new RegExp(`/topics/${topic}/messages/(\\d+)$`).exec(u.pathname);
    if (one) return Number(one[1]) <= n ? { ok: true, status: 200, json: async () => msg(Number(one[1])) } : { ok: false, status: 404, json: async () => ({}) };
    if (!u.pathname.endsWith(`/topics/${topic}/messages`)) return { ok: true, status: 200, json: async () => ({}) };
    const limit = Number(u.searchParams.get("limit") ?? 25);
    const order = u.searchParams.get("order") ?? "asc";
    const gt = /^gt:(\d+)$/.exec(u.searchParams.get("sequencenumber") ?? "");
    const lt = /^lt:(\d+)$/.exec(u.searchParams.get("sequencenumber") ?? "");
    let seqs = [];
    if (order === "asc") {
      const from = gt ? Number(gt[1]) + 1 : 1;
      for (let s = from; s <= n && seqs.length < limit; s++) seqs.push(s);
    } else {
      const from = lt ? Number(lt[1]) - 1 : n;
      for (let s = from; s >= 1 && seqs.length < limit; s--) seqs.push(s);
    }
    const last = seqs[seqs.length - 1];
    const more = order === "asc" ? last !== undefined && last < n : last !== undefined && last > 1;
    const next = more ? `/api/v1/topics/${topic}/messages?limit=${limit}&order=${order}&sequencenumber=${order === "asc" ? "gt" : "lt"}:${last}` : null;
    return { ok: true, status: 200, json: async () => ({ messages: seqs.map(msg), links: { next } }) };
  };
  return { fetchFn, calls, grow: (k) => { n += k; }, get total() { return n; } };
}

// A fake DOM that REFUSES any HTML parsing: setting innerHTML, outerHTML or insertAdjacentHTML throws.
export function installFakeDom() {
  class FNode {}
  class FText extends FNode { constructor(t) { super(); this.text = String(t); } get data() { return this.text; } set data(v) { this.text = String(v); } }
  class FEl extends FNode {
    constructor(tag) { super(); this.tag = tag; this.attrs = {}; this.children = []; this.listeners = {}; this.className = ""; }
    setAttribute(k, v) { this.attrs[k] = v; }
    addEventListener(k, f) { this.listeners[k] = f; }
    append(...kids) { for (const k of kids) this.children.push(k); }
    replaceChildren(...kids) { this.children = kids; }
    insertAdjacentHTML() { throw new Error("HTML write: insertAdjacentHTML"); }
    set innerHTML(_v) { throw new Error("HTML write: innerHTML"); }
    set outerHTML(_v) { throw new Error("HTML write: outerHTML"); }
  }
  globalThis.Node = FNode;
  globalThis.document = {
    createElement: (t) => new FEl(t),
    createElementNS: (_ns, t) => new FEl(t),
    createTextNode: (t) => new FText(t),
  };
  return { FEl, FText };
}

export function textOf(node) {
  if (node === null || node === undefined) return "";
  if (typeof node.text === "string") return node.text;
  return (node.children ?? []).map(textOf).join("");
}
export function walk(node, fn) {
  fn(node);
  for (const c of node.children ?? []) walk(c, fn);
}
