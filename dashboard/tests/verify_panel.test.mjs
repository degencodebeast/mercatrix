// R136: the "Verify this agent" panel: three checks, says where it checked, fails closed on every missing input.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom, textOf } from "./helpers.mjs";

installFakeDom();
const V = await import("../js/ens_verify.mjs");
const { renderVerify, runChecks, ensName } = await import("../js/views_verify.mjs");
const { parseHash } = await import("../js/model.mjs");
const { MORE } = await import("../js/header.mjs");

const FIX = JSON.parse(readFileSync(new URL("./fixtures/ens_verify.json", import.meta.url), "utf8"));
const MATCH = FIX.cases[0];
const NAME = FIX.name;
const UAID = "uaid:aid:abc;uid=0.0.5;nativeId=hedera:mainnet:0.0.5";
const HASH = MATCH.params.running_hash;
const ACCOUNT = MATCH.params.account;
const NOW_S = MATCH.params.now;

const word = (n) => V.fromHex(BigInt(n).toString(16).padStart(64, "0"));
const cat = (...p) => { const o = new Uint8Array(p.reduce((n, x) => n + x.length, 0)); let i = 0; for (const x of p) { o.set(x, i); i += x.length; } return o; };
const pad = (u) => cat(u, new Uint8Array((32 - (u.length % 32)) % 32));
const dyn = (u) => cat(word(u.length), pad(u));
const ret = (v) => cat(word(64), word(0), dyn(cat(word(32), dyn(v))));

function records() {
  const r = structuredClone(MATCH.records);
  r.text["agent-context"] = JSON.stringify({ ...JSON.parse(r.text["agent-context"]), uaid: UAID });
  return r;
}
function fetchFor(r, { evm = "0x" + ACCOUNT, mirrorOk = true, rpcOk = true } = {}) {
  const table = new Map();
  for (const [k, v] of Object.entries(r.text)) table.set(V.hex(V.resolveCalldata(NAME, "text(bytes32,string)", k)), V.utf8(v));
  for (const [k, v] of Object.entries(r.data)) table.set(V.hex(V.resolveCalldata(NAME, "data(bytes32,string)", k)), V.fromHex(v));
  return async (url, init) => {
    if (String(url).includes("/api/v1/accounts/")) return { ok: mirrorOk, status: mirrorOk ? 200 : 500, json: async () => ({ evm_address: evm }) };
    if (!rpcOk) return { ok: false, status: 502, json: async () => ({}) };
    const v = table.get(JSON.parse(init.body).params[0].data.slice(2)) ?? new Uint8Array();
    return { ok: true, status: 200, json: async () => ({ result: "0x" + V.hex(ret(v)) }) };
  };
}
const ctx = (over = {}) => ({
  cfg: { ENS_NAME: NAME, ENS_RPC_URL: "https://rpc.example", MIRROR_BASE_URL: "https://mirror.example", MODE: "LIVE" },
  run: { config: { rec: { k: "config", ph: HASH, ens: NAME } }, identity: { rec: { k: "identity", id: UAID } } },
  data: { status: { policy_hash: HASH } },
  ...over,
});
const deps = (r, o) => ({ fetchFn: fetchFor(r, o), nowS: NOW_S });

test("all three checks verified, and the panel says where it checked and links the raw records", async () => {
  const el = await renderVerify(ctx(), deps(records()));
  const t = textOf(el);
  assert.equal((t.match(/NOT VERIFIED/g) ?? []).length, 0);
  assert.equal((t.match(/VERIFIED/g) ?? []).length, 3);
  assert.ok(t.includes("Checked in your browser against Sepolia"));
  assert.ok(t.includes(`Raw records for ${NAME}`));
});

test("a Policy hash mismatch shows NOT VERIFIED for that check only", async () => {
  const { checks } = await runChecks(ctx({ data: { status: { policy_hash: "ee".repeat(32) } } }), deps(records()));
  assert.deepEqual(checks.map((c) => c.ok), [false, true, true]);
});

for (const [label, make] of [
  ["no ENS name", () => ctx({ cfg: { MIRROR_BASE_URL: "https://m" } })],
  ["no config record", () => ctx({ run: { config: null, identity: { rec: { id: UAID } } } })],
  ["no identity record", () => ctx({ run: { config: { rec: { ph: HASH } }, identity: null } })],
  ["no /status hash", () => ctx({ data: { status: null } })],
]) {
  test(`fail closed: ${label}`, async () => {
    const { checks } = await runChecks(make(), deps(records()));
    assert.equal(checks.length, 3);
    assert.ok(checks.every((c) => !c.ok && c.detail.startsWith("not verified (")));
  });
}

test("fail closed: the mirror node cannot give the trading account", async () => {
  const { checks } = await runChecks(ctx(), deps(records(), { mirrorOk: false }));
  assert.ok(checks.every((c) => !c.ok && /mirror node HTTP 500/.test(c.detail)));
});
test("fail closed: the Sepolia RPC is down", async () => {
  const { checks } = await runChecks(ctx(), deps(records(), { rpcOk: false }));
  assert.ok(checks.every((c) => !c.ok && /rpc HTTP 502/.test(c.detail)));
});
test("fail closed: the UAID names no Hedera account", async () => {
  const c = ctx();
  c.run.identity.rec.id = "uaid:paper:x";
  const { checks } = await runChecks(c, deps(records()));
  assert.ok(checks.every((x) => !x.ok));
});
test("fail closed: the HCS config does not name the ENS name", async () => {
  const c = ctx();
  c.run.config.rec.ens = undefined;
  assert.deepEqual((await runChecks(c, deps(records()))).checks.map((x) => x.ok), [true, false, true]);
});

test("the name comes from config.js or the URL, never hard-coded; bad names are refused", () => {
  assert.equal(ensName({ ENS_NAME: "A.eth" }, ""), "a.eth");
  assert.equal(ensName({}, "?ens=x.eth"), "x.eth");
  assert.equal(ensName({}, ""), null);
  assert.equal(ensName({ ENS_NAME: "bad name.eth" }, ""), null);
  assert.equal(ensName({ ENS_NAME: "javascript:alert(1)" }, ""), null);
});

test("the view is routed and listed under More", () => {
  assert.equal(parseHash("#verify").view, "verify");
  assert.ok(MORE.some((m) => m.id === "verify"));
});

test("ENS_UR_ADDRESS: the default is the research/05 Universal Resolver; a configured address is the one called", async () => {
  assert.equal(V.UNIVERSAL_RESOLVER, "0xeEeEEEeE14D718C2B47D9923Deab1335E144EeEe");
  assert.match(readFileSync(new URL("../config.js", import.meta.url), "utf8"), /ENS_UR_ADDRESS: "0xeEeEEEeE14D718C2B47D9923Deab1335E144EeEe"/);
  const tos = [];
  const inner = fetchFor(records());
  const fetchFn = async (url, init) => { if (init?.body) tos.push(JSON.parse(init.body).params[0].to); return inner(url, init); };
  const mine = "0x" + "12".repeat(20);
  await runChecks(ctx({ cfg: { ...ctx().cfg, ENS_UR_ADDRESS: mine } }), { fetchFn, nowS: NOW_S });
  assert.ok(tos.length > 0 && tos.every((t) => t === mine));
  tos.length = 0;
  await runChecks(ctx(), { fetchFn, nowS: NOW_S });
  assert.ok(tos.every((t) => t === V.UNIVERSAL_RESOLVER));
});

test("fail closed: a malformed ENS_UR_ADDRESS", async () => {
  const { checks } = await runChecks(ctx({ cfg: { ...ctx().cfg, ENS_UR_ADDRESS: "nope" } }), deps(records()));
  assert.ok(checks.every((c) => !c.ok && /ENS_UR_ADDRESS/.test(c.detail)));
});

for (const [label, evm] of [["missing", null], ["malformed", "0x1234"], ["not a string", 7]]) {
  test(`fail closed: the mirror node answers 200 with an evm_address that is ${label}`, async () => {
    const { checks } = await runChecks(ctx(), deps(records(), { evm }));
    assert.equal(checks.length, 3);
    assert.ok(checks.every((c) => !c.ok && c.detail.startsWith("not verified (") && c.detail.includes("the mirror node gave no EVM address")), JSON.stringify(checks));
  });
}

test("the ENS name in the card heading is large: its own class, not the small note", () => {
  const css = readFileSync(new URL("../style.css", import.meta.url), "utf8");
  assert.match(css, /\.ens-name\s*\{[^}]*font-size:\s*24px/);
  assert.match(readFileSync(new URL("../js/views_verify.mjs", import.meta.url), "utf8"), /class: name \? "ens-name" : "small"/);
});
