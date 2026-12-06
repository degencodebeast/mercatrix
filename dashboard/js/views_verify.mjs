// "Verify this agent" (R136): three live checks, run in the browser against Sepolia on every load.
// Fail closed: a missing input, an RPC error or a bad record shows "not verified (reason)", never "verified".
import { h, link } from "./dom.mjs";
import { rpcReader, verifyAgent, DEFAULT_RPC, UNIVERSAL_RESOLVER } from "./ens_verify.mjs";

const LABELS = {
  policy_hash: "Same rules: ENS, Hedera and the running agent show the same policy hash",
  uaid: "Same agent: ENS and Hedera name each other",
  consent: "Account approved: the ENS name lists the Hedera trading account, and the account signed its consent",
};
const ACCOUNT_RE = /nativeId=hedera:(?:mainnet|testnet):(\d+\.\d+\.\d+)/;

export function ensName(cfg, search = globalThis.location?.search ?? "") {
  const q = new URLSearchParams(search).get("ens");
  const v = (cfg.ENS_NAME || q || "").trim().toLowerCase();
  return /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(v) ? v : null;
}

const notVerified = (why) => Object.keys(LABELS).map((name) => ({ name, ok: false, detail: `not verified (${why})` }));

async function tradingAccount(cfg, uaid, fetchFn) {
  const m = ACCOUNT_RE.exec(uaid ?? "");
  if (!m) throw new Error("the UAID names no Hedera account");
  const res = await fetchFn(`${(cfg.MIRROR_BASE_URL ?? "").replace(/\/+$/, "")}/api/v1/accounts/${m[1]}`);
  if (!res.ok) throw new Error(`mirror node HTTP ${res.status}`);
  const evm = (await res.json()).evm_address;
  if (typeof evm !== "string" || !/^0x[0-9a-fA-F]{40}$/.test(evm)) throw new Error("the mirror node gave no EVM address");
  return evm.slice(2).toLowerCase();
}

// The checks for one page load. Never throws; always three results.
export async function runChecks(ctx, { fetchFn = globalThis.fetch?.bind(globalThis), nowS = Math.floor(Date.now() / 1000) } = {}) {
  const name = ensName(ctx.cfg);
  if (!name) return { name: null, checks: notVerified("no ENS name is configured") };
  const cfgRec = ctx.run?.config?.rec;
  const uaid = ctx.run?.identity?.rec?.id ?? null;
  const running = ctx.data?.status?.policy_hash ?? null;
  if (!cfgRec?.ph) return { name, checks: notVerified("no HCS config record read yet") };
  if (!uaid) return { name, checks: notVerified("no HCS identity record read yet") };
  if (!running) return { name, checks: notVerified("no /status policy hash") };
  try {
    const account = await tradingAccount(ctx.cfg, uaid, fetchFn);
    const ur = ctx.cfg.ENS_UR_ADDRESS || UNIVERSAL_RESOLVER; // the constant is only the default (research/05)
    if (!/^0x[0-9a-fA-F]{40}$/.test(ur)) throw new Error("ENS_UR_ADDRESS is not an address");
    const reader = rpcReader(fetchFn, ctx.cfg.ENS_RPC_URL || DEFAULT_RPC, ur);
    const checks = await verifyAgent(reader, name, { runningHash: running, hcsConfigHash: cfgRec.ph, hcsUaid: uaid, hcsEns: cfgRec.ens ?? null, account, now: nowS });
    return { name, checks };
  } catch (e) {
    return { name, checks: notVerified(e instanceof Error ? e.message : "read failed") };
  }
}

export async function renderVerify(ctx, deps = {}) {
  const { name, checks } = await runChecks(ctx, deps);
  const all = checks.length === 3 && checks.every((c) => c.ok);
  const row = (c) => h("tr", {},
    h("td", {}, LABELS[c.name]),
    h("td", {}, h("span", { class: `badge${c.ok ? "" : " changed"}` }, c.ok ? "VERIFIED" : "NOT VERIFIED")),
    h("td", { class: "small" }, c.ok ? c.detail : c.detail.startsWith("not verified") ? c.detail : `not verified (${c.detail})`));
  const raw = name ? link(`https://sepolia.app.ens.domains/${name}`, `Raw records for ${name} (ENS app, Sepolia)`) : null;
  return h("div", {},
    h("div", { class: "sec-head" }, h("h2", {}, "Verify this agent"), h("span", { class: name ? "ens-name" : "small" }, name ?? "no ENS name")),
    h("p", { class: "small" }, "Checked in your browser against Sepolia. Nothing here is signed or sent."),
    h("p", { class: all ? "" : "banner" }, all ? "All three checks passed." : "Not all checks passed: read each reason below."),
    h("div", { class: "scroll" }, h("table", { class: "t" }, h("tbody", {}, checks.map(row)))),
    raw ? h("p", {}, raw) : null);
}
