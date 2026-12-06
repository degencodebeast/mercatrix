// "Run your own agent" home panel. Static text. Each command is the same line as the README "Run your own" block.
// Copy writes the command through copyText; on a failed write the command shows as text. No network call here.
import { h } from "./dom.mjs";

export const COMMANDS = [
  { cmd: "uv sync --frozen", note: "install" },
  { cmd: "export PYTHONPATH=src", note: "path" },
  { cmd: "uv run python -m mercatrix.kit init --dir run", note: "write the PAPER policy" },
  { cmd: "export POLICY_PATH=run/policy.toml STORE_PATH=run/store.db JSONL_PATH=run/records.jsonl", note: "files" },
  { cmd: "export HEDERA_NETWORK=testnet MIRROR_BASE_URL=https://testnet.mirrornode.hedera.com", note: "network" },
  { cmd: "export HEDERA_ACCOUNT_ID=0.0.1 EVM_ADDRESS=0x0000000000000000000000000000000000000000", note: "placeholders" },
  { cmd: "uv run python -m mercatrix.kit start", note: "run the agent" },
  { cmd: "uv run python -m mercatrix.kit status", note: "newest status" },
  { cmd: "uv run python -m mercatrix.kit stop", note: "ask it to stop" },
  { cmd: "uv run python -m mercatrix.ops approve --usd 4 --yes", note: "LIVE only: approves a USD 4 USDC spend allowance from YOUR account to the Prism contract. Read the README first.", warn: true },
  { cmd: "uv run python -m mercatrix.ops canary --market <market id> --yes", note: "LIVE only: places one small real bid from YOUR account, then cancels it. Read the README first.", warn: true },
];

const defaultCopy = (t) => navigator.clipboard.writeText(t);

function row({ cmd, note, warn }, copyText) {
  const status = h("span", { class: "small", role: "status" });
  const btn = h("button", { type: "button", class: "btn ghost copy-cmd", "aria-label": `Copy: ${cmd}`,
    onclick: async () => {
      try { await copyText(cmd); status.textContent = "Copied"; } catch { status.textContent = `Copy failed: ${cmd}`; }
    } }, "Copy");
  return h("li", { class: "run-row" }, h("code", { class: "mono" }, cmd), warn ? null : h("span", { class: "small run-note" }, note), btn, status,
    warn ? h("p", { class: "small run-warn" }, note) : null);
}

// A foldable panel (details, closed at first, no script). The README link shows only when the build names a repo.
export function renderRunPanel({ copyText = defaultCopy, repoUrl = "" } = {}) {
  const base = String(repoUrl ?? "").replace(/\/+$/, "");
  return h("details", { class: "run-panel", "aria-label": "Run your own agent" },
    h("summary", { class: "label" }, "Run your own agent"),
    h("p", { class: "small run-intro" }, "Mercatrix is an open-source market maker for Prism. PAPER mode: live market books, simulated own orders, a local log, no key. Same commands as the README."),
    base ? h("p", { class: "small run-readme" }, h("a", { href: `${base}#run-your-own-paper`, rel: "noopener" }, "README: Run your own (PAPER)")) : null,
    h("ol", { class: "run-list" }, COMMANDS.map((c) => row(c, copyText))));
}
