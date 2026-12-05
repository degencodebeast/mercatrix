// R136: known answers, the shared Python fixture, the Sepolia reader, and fail-closed behaviour.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import * as V from "../js/ens_verify.mjs";

const FIX = JSON.parse(readFileSync(new URL("./fixtures/ens_verify.json", import.meta.url), "utf8"));
const NAME = FIX.name;

test("keccak256 known answers", () => {
  assert.equal(V.hex(V.keccak256(new Uint8Array())), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470");
  assert.equal(V.hex(V.keccak256(V.utf8("abc"))), "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45");
  const long = new Uint8Array(200).fill(0x61); // spans two 136-byte blocks
  assert.equal(V.hex(V.keccak256(long)).length, 64);
});

test("ENS vectors shared with the Python side (namehash, type hash, Sepolia domain separator)", () => {
  assert.equal(V.hex(V.namehash("")), "00".repeat(32));
  assert.equal(V.hex(V.namehash("eth")), "93cdeb708b7545dc668eb9280176169d1c33cfd8ed6f04690a0bcc88a93fc4ae");
  assert.equal(V.hex(V.namehash("foo.eth")), "de9b09fd7c5f901e23a3f19fecc54828e9c848539801e86591bd9801b019f84f");
  assert.equal(V.hex(V.domainSeparator(11155111)), "0e8de794261382cbb6e04b05bebc36d7e32e3461ee7f992d81fb7236a1419cd6");
});

test("secp256k1 recover: private key 1 signs keccak256('abc')", () => {
  const sig = V.fromHex("cb70f179e86b7d58f83ea9f7354e5526ddf59dd18f42cfc052df8e9bed760a837cb89ef6d4cbcf8ea1617111605c555bfd46f29ce437f1646ddb70dfe1bbea6a1c");
  assert.equal(V.recover(V.keccak256(V.utf8("abc")), sig), "7e5f4552091a69125d5dfcb7b8c2659029395bdf"); // the well-known address of key 1
  assert.throws(() => V.recover(new Uint8Array(32), new Uint8Array(65)));
  assert.throws(() => V.recover(new Uint8Array(31), sig));
});

const fakeReader = (r) => ({
  async text(_n, k) { return r.text[k] ?? null; },
  async data(_n, k) { return r.data[k] === undefined ? null : V.fromHex(r.data[k]); },
});
const params = (p) => ({ runningHash: p.running_hash, hcsConfigHash: p.hcs_config_hash, hcsUaid: p.hcs_uaid, hcsEns: p.hcs_ens, account: p.account, now: p.now });

for (const c of FIX.cases) {
  test(`JS verify equals Python ens.verify_agent: ${c.name}`, async () => {
    const got = await V.verifyAgent(fakeReader(c.records), NAME, params(c.params));
    assert.deepEqual(got.map((x) => x.name), ["policy_hash", "uaid", "consent"]);
    assert.deepEqual(got.map((x) => x.ok), c.expected);
    assert.deepEqual(got.map((x) => x.detail), c.expected_detail);
  });
}

// --- the Sepolia reader: eth_call to the Universal Resolver --------------------------------------------------------
const word = (n) => V.fromHex(BigInt(n).toString(16).padStart(64, "0"));
const cat = (...p) => { const o = new Uint8Array(p.reduce((n, x) => n + x.length, 0)); let i = 0; for (const x of p) { o.set(x, i); i += x.length; } return o; };
const padTo32 = (u) => cat(u, new Uint8Array((32 - (u.length % 32)) % 32));
const dyn = (u) => cat(word(u.length), padTo32(u));
// resolve() returns (bytes result, address); result is the inner value as one dynamic item
const resolveReturn = (value) => { const inner = cat(word(32), dyn(value)); return cat(word(64), word(0), dyn(inner)); };

function rpcFor(records) {
  const table = new Map();
  for (const [k, v] of Object.entries(records.text)) table.set(V.hex(V.resolveCalldata(NAME, "text(bytes32,string)", k)), V.utf8(v));
  for (const [k, v] of Object.entries(records.data)) table.set(V.hex(V.resolveCalldata(NAME, "data(bytes32,string)", k)), V.fromHex(v));
  const seen = [];
  const fetchFn = async (url, init) => {
    seen.push(url);
    const call = JSON.parse(init.body).params[0];
    assert.equal(call.to, V.UNIVERSAL_RESOLVER);
    const v = table.get(call.data.slice(2));
    return { ok: true, status: 200, json: async () => ({ jsonrpc: "2.0", id: 1, result: "0x" + V.hex(v ? resolveReturn(v) : resolveReturn(new Uint8Array())) }) };
  };
  return { fetchFn, seen };
}

test("the Sepolia reader returns the records and the checks pass through it", async () => {
  const c = FIX.cases[0];
  const { fetchFn, seen } = rpcFor(c.records);
  const got = await V.verifyAgent(V.rpcReader(fetchFn, "https://rpc.example/"), NAME, params(c.params));
  assert.deepEqual(got.map((x) => x.ok), [true, true, true]);
  assert.ok(seen.every((u) => u === "https://rpc.example/"));
});

// --- fail closed: one test per case; never "verified" -----------------------------------------------------------------
const matchCase = FIX.cases[0];
const noneVerified = (got, reasonPart) => {
  assert.equal(got.length, 3);
  assert.ok(got.every((x) => x.ok === false), JSON.stringify(got));
  if (reasonPart) assert.ok(got.some((x) => x.detail.includes(reasonPart)), JSON.stringify(got));
};
const run = (reader) => V.verifyAgent(reader, NAME, params(matchCase.params));

test("fail closed: RPC HTTP error", async () => {
  noneVerified(await run(V.rpcReader(async () => ({ ok: false, status: 503, json: async () => ({}) }))), "not verified (rpc HTTP 503)");
});
test("fail closed: RPC error object", async () => {
  noneVerified(await run(V.rpcReader(async () => ({ ok: true, status: 200, json: async () => ({ error: { message: "boom" } }) }))), "rpc error: boom");
});
test("fail closed: fetch itself throws", async () => {
  noneVerified(await run(V.rpcReader(async () => { throw new Error("offline"); })), "not verified (offline)");
});
test("fail closed: no result field", async () => {
  noneVerified(await run(V.rpcReader(async () => ({ ok: true, status: 200, json: async () => ({}) }))), "no result");
});
test("fail closed: bad length in the ABI return", async () => {
  const bad = "0x" + V.hex(cat(word(64), word(0), word(9999))); // claims 9999 bytes
  noneVerified(await run(V.rpcReader(async () => ({ ok: true, status: 200, json: async () => ({ result: bad }) }))), "not verified");
});
test("fail closed: result that is not hex", async () => {
  noneVerified(await run(V.rpcReader(async () => ({ ok: true, status: 200, json: async () => ({ result: "0xzz" }) }))), "not verified");
});
test("fail closed: record text that is not valid UTF-8", async () => {
  const table = V.hex(V.resolveCalldata(NAME, "text(bytes32,string)", "agent-context"));
  const fetchFn = async (_u, init) => {
    const d = JSON.parse(init.body).params[0].data.slice(2);
    const v = d === table ? new Uint8Array([0xff, 0xfe]) : new Uint8Array();
    return { ok: true, status: 200, json: async () => ({ result: "0x" + V.hex(resolveReturn(v)) }) };
  };
  noneVerified(await run(V.rpcReader(fetchFn)), "not verified");
});
test("fail closed: recover failure (a zero signature) is malformed, not verified", async () => {
  const c = structuredClone(matchCase.records);
  const key = Object.keys(c.data).find((k) => k.includes("]["));
  const proof = V.fromHex(c.data[key]);
  proof.fill(0, proof.length - 96); // zero the signature words
  c.data[key] = V.hex(proof);
  const got = await run(fakeReader(c));
  assert.equal(got[2].ok, false);
  assert.match(got[2].detail, /malformed/);
});
test("fail closed: a short proof is malformed", async () => {
  const c = structuredClone(matchCase.records);
  const key = Object.keys(c.data).find((k) => k.includes("]["));
  c.data[key] = "00".repeat(40);
  assert.equal((await run(fakeReader(c)))[2].ok, false);
});
test("fail closed: a list with a bad length", async () => {
  const c = structuredClone(matchCase.records);
  c.data["accounts[295]"] = "00".repeat(33);
  assert.equal((await run(fakeReader(c)))[2].ok, false);
});
