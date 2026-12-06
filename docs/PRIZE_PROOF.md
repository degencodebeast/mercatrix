# Prize proof

One row per requirement: the requirement, its status, the proof link and the video timestamp. A row whose proof needs the live run says "pending the live run" and carries a `TODO(13)` marker. `scripts/check_docs.py` fails while any row has no proof link or video timestamp, so the list cannot go in half done.

**Run status:** <!-- TODO(13): LIVE on Hedera mainnet, or PAPER; the HCS topic id and its HashScan link --> pending the live run. The README states the limits: "This is experimental. It has no proven trading edge."

Refuse proof: the Refuse results come from the judge-try panel (the dip-to-60k button and two planted-injection texts, each labelled TEST INPUT), which writes no HCS record and sends no order; the live run shows the Rejected reference with its clause; the live run had no Refuse record unless a new market brought one. <!-- TODO(13): if a new market brought a live Refuse record, link it here and in README.md. -->

## ETHGlobal rules

| Rule | Status | Proof | Video |
|---|---|---|---|
| Public repo, frequent commits | Covered | Commit history (`git log`): at least one commit per ticket, no squash. <!-- TODO(13): public repo URL --> Repo link: pending the live run | n/a |
| AI use disclosed; specs, prompts and planning in the repo | Partly: AI use section is in the README; the planning files are pending | [README AI use](../README.md#ai-use), [docs/planning/](planning/README.md) (index; the files land after the strip pass) <!-- TODO(21): planning files after the strip pass --> | n/a |
| Video 2 to 4 min, own voice | Pending the live run | <!-- TODO(13): video link --> pending the live run | <!-- TODO(13) --> |
| Live deployment for finalists | Pending the live run | <!-- TODO(13): dashboard URL and agent /status URL --> pending the live run | n/a |
| At most 3 partner prizes | Covered | Hedera Smartest DeFi Agent; ENS (code built, see [README ENS identity](../README.md#ens-identity)) | n/a |

## Hedera Smartest DeFi Agent: qualification

| Requirement | Status | Proof | Video |
|---|---|---|---|
| The agent decides and executes at least one DeFi action (an order) | Pending the live run | <!-- TODO(13): HashScan USDC allowance approve; at least one on-chain cancel (Reprice); a fill if any; each with its HCS Decision record --> pending the live run | <!-- TODO(13): scene 1 --> |
| README: setup, architecture, how the agent decides | Covered | [Run your own](../README.md#run-your-own-paper), [Architecture](../README.md#architecture), [How the agent decides](../README.md#how-the-agent-decides) | n/a |
| Video of at most 5 min | Pending the live run | <!-- TODO(13): video link --> pending the live run | <!-- TODO(13) --> |

## Hedera extra points

Claimed: 4 lines.

| Line | Status | Proof | Video |
|---|---|---|---|
| Live data | Claimed; code built | Feeds: Deribit options, Polymarket, Kalshi, Chainlink HBAR/USD, SaucerSwap ([src/mercatrix/feeds/](../src/mercatrix/feeds/)). Each Decision record holds the fair price `f`, its uncertainty `u`, and the references it used (`ref`) with their rule-text hash prefixes (`rh`). <!-- TODO(13): one live Reprice record and its on-chain cancel --> Live record: pending the live run | <!-- TODO(13): scene 1 --> |
| Guardrails | Claimed; code built | On chain: USD 4 USDC allowance to the Prism contract <!-- TODO(13): HashScan link of the approve -->. Code: USD 1 inventory per market, session loss stop USD 2 with REDUCING at 50%, daily loss stop USD 3, 3 breaker trips to HALTED ([policy/policy.live.toml](../policy/policy.live.toml)). The LLM has stop authority, never trade authority ([ADR 0006](adr/0006-llm-stop-authority-only.md)). Signer allowlist ([signer.py](../src/mercatrix/venue/signer.py)), stop-only endpoint, fail-closed preflight, gated re-arm. <!-- TODO(13): a live Hold record with its reason code --> Live Hold record: pending the live run | <!-- TODO(13): scenes 4 and 6 --> |
| HCS audit trail | Claimed; code built | One public topic; the `config` record (Policy hash) comes first; the dashboard shows that hash against `/status` with a match or changed badge ([hcslog.py](../src/mercatrix/hcslog.py)). <!-- TODO(13): mainnet topic id, HashScan link of the config record --> Topic: pending the live run | <!-- TODO(13): scene 8 --> |
| On-chain identity (HCS-14) | Claimed; code built | `uaid:aid:` computed in Python ([hcslog.py](../src/mercatrix/hcslog.py)), posted at each start, right after the `config` record, as the `identity` record; each record's `id` is a short ref to the `identity` record, not the full UAID; recompute with [scripts/recompute_uaid.py](../scripts/recompute_uaid.py). <!-- TODO(13): HashScan link of the identity record and https://hol.org/registry/api/v1/uaids/validate/<uaid> --> UAID: pending the live run | <!-- TODO(13): scene 8 --> |

## Not claimed

| Line | Status | Reason |
|---|---|---|
| ERC-8004 | Not claimed | Its official registry was on Hedera testnet only (research notes, 2026-12-05, not re-checked); a testnet ID for a mainnet agent proves little. HCS-14 covers the identity line. |
| Multiple agents | Not claimed | One agent with one-way LLM roles; a split would be decoration. |
| x402 paid data | Not claimed | The only live Hedera x402 data seller we found was one day old and likely another contest entry (research notes, 2026-12-05, not re-checked); a seller we built ourselves would be paying ourselves. |
| News reader | Not claimed | Not built in this release. |
