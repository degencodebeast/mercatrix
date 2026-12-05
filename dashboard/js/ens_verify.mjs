// R136: "Verify this agent". VERIFY ONLY: keccak256, namehash, the ENSIP-28 consent digest, secp256k1 public-key
// recovery, a read-only Sepolia reader and the three checks. No signing code and no private-key type here.
// The check text and order match mercatrix.ens.verify_agent (Python); a shared fixture proves it.

const M64 = (1n << 64n) - 1n;
const rotl = (x, n) => (n ? ((x << BigInt(n)) | (x >> BigInt(64 - n))) & M64 : x);
const RC = [];
for (let i = 0, R = 1; i < 24; i++) {
  let c = 0n;
  for (let j = 0; j < 7; j++) {
    R = ((R << 1) ^ ((R >> 7) * 0x71)) % 256;
    if (R & 2) c ^= 1n << BigInt((1 << j) - 1);
  }
  RC.push(c);
}
const ROTC = [1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14, 27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44];
const PILN = [10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4, 15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1];

function permute(st) {
  const bc = new Array(5);
  for (let round = 0; round < 24; round++) {
    for (let i = 0; i < 5; i++) bc[i] = st[i] ^ st[i + 5] ^ st[i + 10] ^ st[i + 15] ^ st[i + 20];
    for (let i = 0; i < 5; i++) {
      const t = bc[(i + 4) % 5] ^ rotl(bc[(i + 1) % 5], 1);
      for (let j = 0; j < 25; j += 5) st[j + i] ^= t;
    }
    let t = st[1];
    for (let i = 0; i < 24; i++) {
      const j = PILN[i];
      const b0 = st[j];
      st[j] = rotl(t, ROTC[i]);
      t = b0;
    }
    for (let j = 0; j < 25; j += 5) {
      for (let i = 0; i < 5; i++) bc[i] = st[j + i];
      for (let i = 0; i < 5; i++) st[j + i] ^= (~bc[(i + 1) % 5] & M64) & bc[(i + 2) % 5];
    }
    st[0] ^= RC[round];
  }
}

export function keccak256(bytes) {
  const rate = 136;
  const padded = new Uint8Array(Math.ceil((bytes.length + 1) / rate) * rate);
  padded.set(bytes);
  padded[bytes.length] ^= 0x01;
  padded[padded.length - 1] ^= 0x80;
  const st = new Array(25).fill(0n);
  for (let off = 0; off < padded.length; off += rate) {
    for (let i = 0; i < rate / 8; i++) {
      let lane = 0n;
      for (let b = 7; b >= 0; b--) lane = (lane << 8n) | BigInt(padded[off + i * 8 + b]);
      st[i] ^= lane;
    }
    permute(st);
  }
  const out = new Uint8Array(32);
  for (let i = 0; i < 4; i++) for (let b = 0; b < 8; b++) out[i * 8 + b] = Number((st[i] >> BigInt(8 * b)) & 0xffn);
  return out;
}

// --- byte helpers ---------------------------------------------------------------------------------------------
const enc = new TextEncoder();
export const utf8 = (s) => enc.encode(s);
export const hex = (u8) => Array.from(u8, (b) => b.toString(16).padStart(2, "0")).join("");
export function fromHex(s) {
  const t = s.replace(/^0x/, "");
  if (t.length % 2 || /[^0-9a-fA-F]/.test(t)) throw new Error("bad hex");
  const out = new Uint8Array(t.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(t.slice(i * 2, i * 2 + 2), 16);
  return out;
}
const concat = (...parts) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
};
const toBig = (u8) => (u8.length ? BigInt("0x" + hex(u8)) : 0n);
const word = (n) => fromHex(BigInt(n).toString(16).padStart(64, "0"));

export function namehash(name) {
  let node = new Uint8Array(32);
  if (name) for (const label of name.split(".").reverse()) node = keccak256(concat(node, keccak256(utf8(label))));
  return node;
}

// --- ENSIP-28 consent digest -------------------------------------------------------------------------------------
export const SEPOLIA_CHAIN_ID = 11155111;
export const HEDERA_CHAIN_ID = 295; // [I] unchecked as the accountChainId; same constant as the Python side
const CONSENT_TYPEHASH = keccak256(utf8("Consent(bytes32 node,uint256 accountChainId,address account,uint256 expiresAt)"));
const DOMAIN_TYPEHASH = keccak256(utf8("EIP712Domain(string name,string version,uint256 chainId)"));

export const domainSeparator = (chainId) =>
  keccak256(concat(DOMAIN_TYPEHASH, keccak256(utf8("ENS Name Owned Accounts")), keccak256(utf8("1")), word(chainId)));

export function consentDigest(node, accountChainId, account, expiresAt, chainId = SEPOLIA_CHAIN_ID) {
  const pad = concat(new Uint8Array(12), fromHex(account));
  const struct = keccak256(concat(CONSENT_TYPEHASH, node, word(accountChainId), pad, word(expiresAt)));
  return keccak256(concat(new Uint8Array([0x19, 0x01]), domainSeparator(chainId), struct));
}

// --- secp256k1 recover (public values only) ----------------------------------------------------------------------------
const P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2Fn;
const N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141n;
const G = [0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798n, 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8n];
const mod = (a, m = P) => ((a % m) + m) % m;
function powmod(b, e, m) {
  let r = 1n;
  b = mod(b, m);
  while (e > 0n) { if (e & 1n) r = (r * b) % m; b = (b * b) % m; e >>= 1n; }
  return r;
}
const inv = (a, m = P) => powmod(a, m - 2n, m); // P and N are prime

function add(a, b) {
  if (!a) return b;
  if (!b) return a;
  let lam;
  if (a[0] === b[0]) {
    if (mod(a[1] + b[1]) === 0n) return null;
    lam = mod(3n * a[0] * a[0] * inv(2n * a[1]));
  } else lam = mod((b[1] - a[1]) * inv(b[0] - a[0]));
  const x = mod(lam * lam - a[0] - b[0]);
  return [x, mod(lam * (a[0] - x) - a[1])];
}
function mul(k, pt) {
  let out = null;
  while (k > 0n) { if (k & 1n) out = add(out, pt); pt = add(pt, pt); k >>= 1n; }
  return out;
}

// The signer address (40 hex, lower case) of a 65-byte r||s||v signature over a 32-byte digest. Throws on bad input.
export function recover(digest, sig) {
  if (digest.length !== 32 || sig.length !== 65) throw new Error("digest must be 32 bytes and the signature 65 bytes");
  const r = toBig(sig.slice(0, 32));
  const s = toBig(sig.slice(32, 64));
  let v = sig[64];
  if (v === 0 || v === 1) v += 27;
  if ((v !== 27 && v !== 28) || !(r > 0n && r < N && s > 0n && s < N)) throw new Error("bad signature values");
  const y2 = mod(r ** 3n + 7n);
  let y = powmod(y2, (P + 1n) / 4n, P);
  if (mod(y * y) !== y2) throw new Error("r is not on the curve");
  if ((y & 1n) !== BigInt(v - 27)) y = P - y;
  const z = toBig(digest);
  const rinv = inv(r, N);
  const pt = add(mul(mod(s * rinv, N), [r, y]), mul(mod(-z * rinv, N), G));
  if (!pt) throw new Error("recovery failed");
  return hex(keccak256(concat(word(pt[0]), word(pt[1]))).slice(12));
}

// --- ABI (read side) ------------------------------------------------------------------------------------------------
const pad32 = (u8) => concat(u8, new Uint8Array((32 - (u8.length % 32)) % 32));
const dyn = (u8) => concat(word(u8.length), pad32(u8));

function dnsEncode(name) {
  return concat(...name.split(".").map((l) => concat(new Uint8Array([l.length]), utf8(l))), new Uint8Array([0]));
}
const selector = (sig) => keccak256(utf8(sig)).slice(0, 4);

// text(bytes32,string) and data(bytes32,string): ENSIP-5 and ENSIP-24
const innerCall = (sig, node, key) => concat(selector(sig), node, word(64), dyn(utf8(key)));

export function resolveCalldata(name, sig, key) {
  const inner = innerCall(sig, namehash(name), key);
  const dns = dnsEncode(name);
  return concat(selector("resolve(bytes,bytes)"), word(64), word(64 + 32 + pad32(dns).length), dyn(dns), dyn(inner));
}

// One dynamic value (bytes or string) starting at word 0's offset. Throws on any bad length.
function readDynamic(buf, at = 0) {
  if (buf.length < at + 32) throw new Error("short data");
  const off = Number(toBig(buf.slice(at, at + 32)));
  if (!Number.isSafeInteger(off) || buf.length < off + 32) throw new Error("bad offset");
  const len = Number(toBig(buf.slice(off, off + 32)));
  if (!Number.isSafeInteger(len) || buf.length < off + 32 + len) throw new Error("bad length");
  return buf.slice(off + 32, off + 32 + len);
}

// resolve(...) returns (bytes result, address resolver); `result` is the inner return value.
export function decodeResolve(ret) {
  const inner = readDynamic(ret, 0);
  return inner.length ? readDynamic(inner, 0) : null;
}

export const UNIVERSAL_RESOLVER = "0xeEeEEEeE14D718C2B47D9923Deab1335E144EeEe"; // [E research 05]; same on Sepolia
export const DEFAULT_RPC = "https://ethereum-sepolia-rpc.publicnode.com";

// A read-only reader: JSON-RPC eth_call to the Universal Resolver. Any RPC error throws (the checks fail closed).
export function rpcReader(fetchFn, rpcUrl = DEFAULT_RPC, resolver = UNIVERSAL_RESOLVER) {
  async function call(name, sig, key) {
    const res = await fetchFn(rpcUrl, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_call", params: [{ to: resolver, data: "0x" + hex(resolveCalldata(name, sig, key)) }, "latest"] }),
    });
    if (!res.ok) throw new Error(`rpc HTTP ${res.status}`);
    const body = await res.json();
    if (body.error) throw new Error(`rpc error: ${body.error.message ?? "unknown"}`);
    if (typeof body.result !== "string") throw new Error("rpc gave no result");
    return decodeResolve(fromHex(body.result));
  }
  return {
    async text(name, key) {
      const v = await call(name, "text(bytes32,string)", key);
      return v === null ? null : new TextDecoder("utf-8", { fatal: true }).decode(v);
    },
    data: (name, key) => call(name, "data(bytes32,string)", key),
  };
}

// --- the three checks -----------------------------------------------------------------------------------------------
const MAX_EXPIRY_S = 2 * 365 * 86400;
const check = (name, ok, detail) => ({ name, ok, detail });

async function context(reader, name) {
  const raw = await reader.text(name, "agent-context");
  if (!raw) return null;
  try {
    const v = JSON.parse(raw);
    return v !== null && typeof v === "object" && !Array.isArray(v) ? v : null;
  } catch { return null; }
}
const nonEmptyStr = (v) => typeof v === "string" && v !== "";

function checkHash(ctx, running, hcs) {
  if (ctx === null) return check("policy_hash", false, "agent-context is missing or not JSON");
  const h = ctx.policy_hash;
  if (!nonEmptyStr(h)) return check("policy_hash", false, "agent-context has no policy_hash");
  if (!(h === hcs && hcs === running)) return check("policy_hash", false, "ENS, HCS config and running Policy hashes differ");
  return check("policy_hash", true, "ENS = HCS config = running");
}

function checkUaid(ctx, name, hcsUaid, hcsEns) {
  if (ctx === null) return check("uaid", false, "agent-context is missing or not JSON");
  if (!nonEmptyStr(ctx.uaid) || ctx.uaid !== hcsUaid) return check("uaid", false, "agent-context UAID is not the HCS identity UAID");
  if (hcsEns !== name) return check("uaid", false, "the HCS config record does not name this ENS name");
  return check("uaid", true, "UAID matches and the HCS config names the ENS name");
}

class ReadFail extends Error {}
const readData = async (reader, name, key) => {
  try { return await reader.data(name, key); } catch (e) { throw new ReadFail(e instanceof Error ? e.message : "read failed"); }
};

async function checkConsent(reader, name, account, now) {
  const acct = account.toLowerCase().replace(/^0x/, "");
  const chain = HEDERA_CHAIN_ID;
  let signer;
  try {
    const listed = await readData(reader, name, `accounts[${chain}]`);
    if (!listed || listed.length === 0 || listed.length % 32) return check("consent", false, "no accounts list for the Hedera chain");
    const words = [];
    for (let i = 0; i < listed.length; i += 32) words.push(hex(listed.slice(i + 12, i + 32)));
    if (!words.includes(acct)) return check("consent", false, "the trading account is not in the ENS accounts list");
    const proof = await readData(reader, name, `accounts[${chain}][0x${acct}]`);
    if (!proof || proof.length === 0) return check("consent", false, "no consent proof for the trading account");
    if (proof.length < 64) throw new Error("short proof");
    const expires = toBig(proof.slice(0, 32));
    const sig = readDynamic(proof, 32);
    if (!(BigInt(now) < expires && expires <= BigInt(now) + BigInt(MAX_EXPIRY_S))) return check("consent", false, "the consent has expired or runs over two years");
    const digest = consentDigest(namehash(name), chain, acct, expires);
    signer = recover(digest, sig);
  } catch (e) {
    if (e instanceof ReadFail) throw e;
    return check("consent", false, "the consent record is malformed");
  }
  return signer === acct ? check("consent", true, "consent signature valid for the trading account")
    : check("consent", false, "the signature does not recover to the trading account");
}

// Fail closed: a reader error (RPC, bad length, bad UTF-8) is "not verified (reason)", never "verified".
export async function verifyAgent(reader, name, { runningHash, hcsConfigHash, hcsUaid, hcsEns, account, now }) {
  const guard = async (checkName, fn) => {
    try { return await fn(); } catch (e) { return check(checkName, false, `not verified (${e instanceof Error ? e.message : "read failed"})`); }
  };
  let ctx;
  let ctxErr = null;
  try { ctx = await context(reader, name); } catch (e) { ctxErr = e; }
  const fail = (n) => check(n, false, `not verified (${ctxErr instanceof Error ? ctxErr.message : "read failed"})`);
  return [
    ctxErr ? fail("policy_hash") : checkHash(ctx, runningHash, hcsConfigHash),
    ctxErr ? fail("uaid") : checkUaid(ctx, name, hcsUaid, hcsEns),
    await guard("consent", () => checkConsent(reader, name, account, now)),
  ];
}
