// Ticket 24: the "Run your own agent" home panel. Static text, Copy buttons, no network, no HTML parsing.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const P = await import("../js/run_panel.mjs");
const readme = readFileSync(new URL("../../README.md", import.meta.url), "utf8");
const readmeLines = readme.split("\n").map((l) => l.replace(/\s+#\s.*$/, "").trimEnd());

const buttons = (el) => { const out = []; walk(el, (n) => { if (n.tag === "button") out.push(n); }); return out; };

test("Failing test: every command in the panel appears verbatim in README.md", () => {
  assert.ok(P.COMMANDS.length >= 5);
  for (const c of P.COMMANDS) {
    const inFence = readmeLines.includes(c.cmd);
    const inInline = readme.includes("`" + c.cmd + "`");
    assert.ok(inFence || inInline, `not in README: ${c.cmd}`);
  }
});

test("Failing test: no invented flag, only the kit and ops commands that exist", () => {
  const all = P.COMMANDS.map((c) => c.cmd).join("\n");
  assert.doesNotMatch(all, /--paper|--live/);
  for (const sub of ["kit init", "kit start", "kit status", "kit stop", "ops approve", "ops canary"]) assert.ok(all.includes(sub), sub);
});

test("Failing test: every ops command runs through uv and the canary row warns LIVE only", () => {
  const ops = P.COMMANDS.filter((c) => c.cmd.includes("mercatrix.ops"));
  assert.equal(ops.length, 2);
  for (const c of ops) { assert.ok(c.cmd.startsWith("uv run python -m mercatrix.ops "), c.cmd); assert.ok(c.warn, c.cmd); }
  const canary = ops.find((c) => c.cmd.includes("ops canary"));
  assert.equal(canary.cmd, "uv run python -m mercatrix.ops canary --market <market id> --yes");
  assert.match(canary.note, /^LIVE only: places one small real bid from YOUR account/);
  const el = P.renderRunPanel({ copyText: async () => {} });
  assert.ok(textOf(el).includes(canary.note));
});

test("Failing test: the panel renders each command as text with one Copy button each", () => {
  const el = P.renderRunPanel({ copyText: async () => {} });
  const text = textOf(el);
  assert.ok(text.includes("Run your own agent"));
  for (const c of P.COMMANDS) assert.ok(text.includes(c.cmd), c.cmd);
  assert.equal(buttons(el).length, P.COMMANDS.length);
});

test("Failing test: Copy writes the exact command through the injected function", async () => {
  const seen = [];
  const el = P.renderRunPanel({ copyText: async (t) => { seen.push(t); } });
  const bs = buttons(el);
  for (let i = 0; i < bs.length; i++) await bs[i].listeners.click();
  assert.deepEqual(seen, P.COMMANDS.map((c) => c.cmd));
});

test("Failing test: a failed clipboard write shows the command text", async () => {
  const el = P.renderRunPanel({ copyText: async () => { throw new Error("denied"); } });
  await buttons(el)[0].listeners.click();
  let status = null;
  walk(el, (n) => { if (!status && n.attrs?.role === "status") status = n; });
  assert.equal(status.textContent, `Copy failed: ${P.COMMANDS[0].cmd}`);
});

test("Failing test: the panel source has no network call and no HTML write", () => {
  const src = readFileSync(new URL("../js/run_panel.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(src, /fetch\(|XMLHttpRequest|WebSocket|innerHTML|outerHTML|insertAdjacentHTML/);
  const home = readFileSync(new URL("../js/home.mjs", import.meta.url), "utf8");
  assert.ok(home.includes("renderRunPanel"));
});

test("the ops approve row carries the exact LIVE warning label", () => {
  const row = P.COMMANDS.find((c) => c.cmd.includes("ops approve"));
  assert.equal(row.note, "LIVE only: approves a USD 4 USDC spend allowance from YOUR account to the Prism contract. Read the README first.");
  const el = P.renderRunPanel({ copyText: async () => {} });
  assert.ok(textOf(el).includes(row.note));
});

test("the approve warning shows at every width: own line, not in the .run-note column, never hidden", () => {
  const el = P.renderRunPanel({ copyText: async () => {} });
  const warns = [];
  const inNote = [];
  walk(el, (n) => {
    if (n.className === "small run-warn") warns.push(n);
    if (String(n.className).includes("run-note")) inNote.push(textOf(n));
  });
  assert.equal(warns.length, 2, "one run-warn per LIVE row");
  assert.ok(textOf(warns[0]).startsWith("LIVE only: approves a USD 4 USDC"));
  assert.ok(textOf(warns[1]).startsWith("LIVE only: places one small real bid"));
  assert.ok(!inNote.some((t) => t.includes("LIVE only")));
  const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
  const rules = [...css.matchAll(/([^{}]*\.run-warn[^{}]*)\{([^}]*)\}/g)];
  assert.ok(rules.length >= 1);
  for (const [, , body] of rules) assert.doesNotMatch(body, /display\s*:\s*none/);
  assert.doesNotMatch(css, /\.run-warn[^{]*\{[^}]*max-width/);
  assert.match(css, /\.run-warn\s*\{[^}]*flex:\s*0 0 100%/);
});

test("31: the panel folds (details, closed by default), says what Mercatrix is, keeps the 6 commands", () => {
  const el = P.renderRunPanel({ copyText: async () => {} });
  assert.equal(el.tag, "details");
  assert.equal(el.attrs.open, undefined, "closed by default");
  const kids = el.children.map((c) => c.tag);
  assert.equal(kids[0], "summary");
  const text = textOf(el);
  assert.ok(text.includes("an open-source market maker for Prism"));
  assert.ok(!text.includes("Prism's"));
  for (const sub of ["kit init", "kit start", "kit status", "kit stop", "ops approve", "ops canary"]) assert.ok(P.COMMANDS.some((c) => c.cmd.includes(sub)), sub);
  assert.equal(P.COMMANDS.length, 11);
});

test("31: the README link shows with a repo URL and is hidden without one", () => {
  const links = (el) => { const out = []; walk(el, (n) => { if (n.tag === "a") out.push(n.attrs.href); }); return out; };
  assert.deepEqual(links(P.renderRunPanel({ repoUrl: "https://example.test/org/repo/" })), ["https://example.test/org/repo#run-your-own-paper"]);
  assert.deepEqual(links(P.renderRunPanel({ repoUrl: "" })), []);
  assert.deepEqual(links(P.renderRunPanel({})), []);
});
