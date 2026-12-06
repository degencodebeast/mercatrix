# Prize proof

One row per requirement: the requirement, its status, the proof link, and the video timestamp. Verified with `python scripts/check_docs.py`.

**Run status:** LIVE on Hedera mainnet since 2026-12-06 UTC. HCS topic [`0.0.10978255`](https://hashscan.io/mainnet/topic/0.0.10978255), mainnet account `0.0.10976519`, live board at [mercatrix-dashboard.vercel.app](https://mercatrix-dashboard.vercel.app), ENS [`mercatrix.eth`](https://sepolia.app.ens.domains/mercatrix.eth) on Sepolia. Experimental, capped at USD 4, with no proven trading edge.

Refuse proof: the judge-try panel demonstrates Refuse on the dip-to-60k and two planted-injection inputs (labelled TEST INPUT, with no HCS write and no order), while the live run logs the rejected Polymarket reference and its differing clause on Hedera.

## ETHGlobal rules

| Rule | Status | Proof | Video |
|---|---|---|---|
| Public repo, frequent commits | Covered | [github.com/degencodebeast/mercatrix](https://github.com/degencodebeast/mercatrix) (incremental commits per feature, no squash) | n/a |
| AI use disclosed; specs, prompts and planning in the repo | Covered | [README AI use](../README.md#ai-use), [docs/adr/](adr/), [docs/planning/](planning/README.md) | n/a |
| Video 2 to 4 min, own voice | Covered | Uploaded on the ETHGlobal submission page (under 4 min, own voice) | 0:00 to 3:45 |
| Live deployment for finalists | Covered | [Live dashboard](https://mercatrix-dashboard.vercel.app) · [ENS live verifier](https://mercatrix-dashboard.vercel.app/verify) · [Prism live HBAR order book](https://prism.market/market/01a21f34-190a-7438-8573-f4f28d5ca552) | 0:00 |
| At most 3 partner prizes | Covered | Hedera Smartest DeFi Agent; ENS ([README ENS identity](../README.md#ens-identity)) | 1:58, 2:44 |

## Hedera Smartest DeFi Agent: qualification

| Requirement | Status | Proof | Video |
|---|---|---|---|
| The agent decides and executes at least one DeFi action (an order) | Covered | Resting USD 1 live order on [Prism HBAR market](https://prism.market/market/01a21f34-190a-7438-8573-f4f28d5ca552) (account `0.0.10976519`); confirmed mainnet on-chain cancels (`cancelAuthorization` on contract `0.0.10942279`): [REPRICE #276](https://hashscan.io/mainnet/transaction/1796561810.209434104), [REPRICE #282](https://hashscan.io/mainnet/transaction/1796562079.992889104), [PULL #308](https://hashscan.io/mainnet/transaction/1796564159.300979409) | 1:00, 1:58 |
| README: setup, architecture, how the agent decides | Covered | [Run it yourself](../README.md#run-it-yourself-paper), [Architecture](../README.md#architecture), [How it works](../README.md#how-it-works) | n/a |
| Video of at most 5 min | Covered | Uploaded on the ETHGlobal submission page (under 4 min, satisfying both ETHGlobal and Hedera) | 0:00 to 3:45 |

## Hedera extra points

Claimed: 4 lines.

| Line | Status | Proof | Video |
|---|---|---|---|
| Live data | Covered | Feeds: Deribit options, Polymarket, Kalshi, Chainlink HBAR/USD, SaucerSwap ([src/mercatrix/feeds/](../src/mercatrix/feeds/)). Live HBAR reprices on Chainlink fair-price moves ([REPRICE #276](https://hashscan.io/mainnet/transaction/1796561810.209434104), [REPRICE #282](https://hashscan.io/mainnet/transaction/1796562079.992889104)) and stale-feed pull ([PULL #308](https://hashscan.io/mainnet/transaction/1796564159.300979409)). | 1:00, 1:42 |
| Guardrails | Covered | On-chain USD 4 USDC allowance (`0.0.456858` to `0.0.10942279`), USD 1/market inventory cap, USD 2 session / USD 3 daily loss stops, 3 breaker trips to `HALTED` ([policy/policy.live.toml](../policy/policy.live.toml)), stop-only LLM authority ([ADR 0006](adr/0006-llm-stop-authority-only.md)), raw `TransactionBody` allowlist signer ([signer.py](../src/mercatrix/venue/signer.py)), stop-only `POST /stop`, live prompt-injection defense ([Judge try](https://mercatrix-dashboard.vercel.app/board#try)). | 1:00, 2:28 |
| HCS audit trail | Covered | Public mainnet topic [`0.0.10978255`](https://hashscan.io/mainnet/topic/0.0.10978255) ([mirror node messages](https://mainnet-public.mirrornode.hedera.com/api/v1/topics/0.0.10978255/messages?limit=25&order=desc)). Policy hash committed first in the `config` record and verified live on [HCS audit](https://mercatrix-dashboard.vercel.app/board#audit) ([hcslog.py](../src/mercatrix/hcslog.py)). | 1:58 |
| On-chain identity (HCS-14) | Covered | `uaid:aid:3KGwLnx4mYpHcaet2uV6MTuo3bmXDjaJwGcmeGBWHm4kkUe9HaGsiuMHNhbDxHUEe6;uid=0;registry=self;proto=hybrid;nativeId=hedera:mainnet:0.0.10976519` posted in the topic `identity` record, linked by 8-hex SHA-256 ref `b4295b69` on every decision record ([hcslog.py](../src/mercatrix/hcslog.py)), recomputable offline via [scripts/recompute_uaid.py](../scripts/recompute_uaid.py) and checked live on [HCS audit](https://mercatrix-dashboard.vercel.app/board#audit). | 1:58 |

## ENS (Best Integration of AI Agents with ENSv2)

| Requirement | Status | Proof | Video |
|---|---|---|---|
| Registered on Sepolia or Mainnet, resolves live with no hard-coded values | Covered | [`mercatrix.eth`](https://sepolia.app.ens.domains/mercatrix.eth) on Sepolia; live browser verifier at [mercatrix-dashboard.vercel.app/verify](https://mercatrix-dashboard.vercel.app/verify) reads ENSIP-26 `agent-context` and ENSIP-28 owned-account consent records via the Sepolia Universal Resolver ([ens.py](../src/mercatrix/ens.py), [ens_verify.mjs](../dashboard/js/ens_verify.mjs)). | 2:44 |

## Not claimed

| Line | Status | Reason |
|---|---|---|
| ERC-8004 | Not claimed | Official registry was on Hedera testnet only; HCS-14 covers mainnet agent identity. |
| Multiple agents | Not claimed | Single agent with stop-only LLM roles; splitting into multiple agents would be decoration. |
| x402 paid data | Not claimed | No independent mainnet Hedera x402 data seller was available; self-paying would not be genuine. |
| News reader | Not claimed | Not built in this release. |
