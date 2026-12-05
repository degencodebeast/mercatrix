// 12f d2: a view body is rewritten only when its data changed; an open details element survives a rewrite.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const D = await import("../js/dom.mjs");

const row = (seq) => ({ seq, rec: { k: "hold", m: "m1" } });
const data = (seqs, status = {}) => ({ rows: seqs.map(row), status: { state: "ACTIVE", capital_used_usd: 0, at: "2026-12-05T17:00:00Z", ...status }, starting: false });

test("d2: no rewrite when the seq and state are unchanged, even if the status time moved", () => {
  for (const view of ["board", "receipts", "audit", "markets", "policy", "proof"]) {
    const a = M.redrawKey(view, data([1, 2]));
    const b = M.redrawKey(view, data([1, 2], { at: "2026-12-05T17:00:10Z" }));
    assert.equal(M.needsRedraw({ drawn: true, view, lastKey: a, data: data([1, 2], { at: "2026-12-05T17:00:10Z" }) }), false, view);
    assert.equal(a, b, view);
  }
});

test("d2: a rewrite when a new seq lands, when the state changes, and on first draw", () => {
  const a = M.redrawKey("receipts", data([1, 2]));
  assert.equal(M.needsRedraw({ drawn: true, view: "receipts", lastKey: a, data: data([1, 2, 3]) }), true);
  assert.equal(M.needsRedraw({ drawn: true, view: "board", lastKey: M.redrawKey("board", data([1])), data: data([1], { state: "HALTED" }) }), true);
  assert.equal(M.needsRedraw({ drawn: false, view: "board", lastKey: a, data: data([1, 2]) }), true);
});

test("d2: a rewrite when the data turns stale, with no new record", () => {
  const k = M.redrawKey("board", data([1]), false);
  assert.equal(M.needsRedraw({ drawn: true, view: "board", lastKey: k, data: data([1]), stale: true }), true);
});

test("d2: try and rules never rewrite on a poll", () => {
  assert.equal(M.needsRedraw({ drawn: true, view: "try", lastKey: "x", data: data([1, 2, 3]) }), false);
  assert.equal(M.needsRedraw({ drawn: true, view: "rules", lastKey: "x", data: data([1, 2, 3]) }), false);
});

test("d2: an open details element stays open after a redraw", async () => {
  const mk = (open) => { const d = document.createElement("details"); if (open) d.attrs.open = ""; return d; };
  let root = { kids: [mk(false), mk(true), mk(false)] };
  root.querySelectorAll = (sel) => root.kids.filter((d) => sel === "details" || d.attrs.open !== undefined);
  await D.keepOpen(root, async () => { root.kids = [mk(false), mk(false), mk(false)]; });
  assert.deepEqual(root.kids.map((d) => d.attrs.open !== undefined), [false, true, false]);
});

test("12f-3: keepOpen re-opens by data-key, so a new newest row does not move the open one", async () => {
  const mk = (key, open) => { const d = document.createElement("details"); d.attrs["data-key"] = String(key); if (open) d.attrs.open = ""; return d; };
  let root = { kids: [mk(9, true), mk(8, false)] };
  root.querySelectorAll = (sel) => root.kids.filter((d) => sel === "details" || d.attrs.open !== undefined);
  await D.keepOpen(root, async () => { root.kids = [mk(12, false), mk(9, false), mk(8, false)]; });
  assert.deepEqual(root.kids.map((d) => [d.attrs["data-key"], d.attrs.open !== undefined]), [["12", false], ["9", true], ["8", false]]);
});

test("12f-3: the More menu carries a stable data-key", () => {
  const src = readFileSync(new URL("../js/header.mjs", import.meta.url), "utf8");
  assert.match(src, /h\("details", \{ class: "more", "data-key": "more" \}/);
});

test("d2: app.mjs draws through needsRedraw and keepOpen", () => {
  const src = readFileSync(new URL("../js/app.mjs", import.meta.url), "utf8");
  assert.match(src, /needsRedraw\(/);
  assert.match(src, /keepOpen\(/);
});

test("12f L2: More stays open across a poll redraw of the same view, and is closed after a view change", async () => {
  const mk = (open) => { const d = document.createElement("details"); d.attrs["data-key"] = "more"; if (open) d.attrs.open = ""; return d; };
  const mkRoot = () => { const r = { kids: [mk(true)] }; r.querySelectorAll = (sel) => r.kids.filter((d) => sel === "details" || d.attrs.open !== undefined); return r; };
  const same = mkRoot();
  await D.redrawKeeping(same, async () => { same.kids = [mk(false)]; }, true);
  assert.equal(same.kids[0].attrs.open !== undefined, true);
  const changed = mkRoot();
  await D.redrawKeeping(changed, async () => { changed.kids = [mk(false)]; }, false);
  assert.equal(changed.kids[0].attrs.open !== undefined, false);
  const src = readFileSync(new URL("../js/app.mjs", import.meta.url), "utf8");
  assert.match(src, /redrawKeeping\(/);
});

test("12f L3: a changed topicCount or its error redraws the audit view with no new record", () => {
  const base = data([1, 2]);
  const a = M.redrawKey("audit", { ...base, topicCount: 5, topicError: null });
  assert.notEqual(a, M.redrawKey("audit", { ...base, topicCount: 6, topicError: null }));
  assert.notEqual(a, M.redrawKey("audit", { ...base, topicCount: 5, topicError: "boom" }));
  assert.equal(M.needsRedraw({ drawn: true, view: "audit", lastKey: a, data: { ...base, topicCount: 6, topicError: null } }), true);
});
