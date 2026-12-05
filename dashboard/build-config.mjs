// Vercel build step: node build-config.mjs  -> writes config.js from environment variables (R120).
// No secret is read: these four values are public. MODE must be LIVE or PAPER; anything else stops the build.
import { writeFileSync } from "node:fs";

const env = process.env;
const mode = env.MODE ?? "PAPER";
if (mode !== "LIVE" && mode !== "PAPER") {
  console.error(`MODE must be LIVE or PAPER, got ${JSON.stringify(mode)}`);
  process.exit(1);
}
if (mode === "LIVE" && !env.HCS_TOPIC_ID) {
  console.error("MODE=LIVE needs HCS_TOPIC_ID");
  process.exit(1);
}
const cfg = {
  API_BASE_URL: (env.API_BASE_URL ?? "").replace(/\/+$/, ""),
  HCS_TOPIC_ID: env.HCS_TOPIC_ID ?? "",
  MIRROR_BASE_URL: (env.MIRROR_BASE_URL ?? "https://mainnet-public.mirrornode.hedera.com").replace(/\/+$/, ""),
  MODE: mode,
  REPO_URL: env.REPO_URL ?? "",
  ENS_NAME: env.ENS_NAME ?? "",
  ENS_RPC_URL: (env.ENS_RPC_URL ?? "").replace(/\/+$/, ""),
  ENS_UR_ADDRESS: env.ENS_UR_ADDRESS ?? "0xeEeEEEeE14D718C2B47D9923Deab1335E144EeEe", // Universal Resolver (research/05)
};
writeFileSync(new URL("./config.js", import.meta.url), `window.MX_CONFIG = ${JSON.stringify(cfg, null, 2)};\n`);
console.log(`config.js written: MODE=${cfg.MODE}`);
