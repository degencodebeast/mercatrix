# Mercatrix

The market-making agent that reads prediction-market rules before it quotes.

Live on Hedera mainnet on Prism (HCS topic [`0.0.10978255`](https://hashscan.io/mainnet/topic/0.0.10978255), ENS [`mercatrix.eth`](https://sepolia.app.ens.domains/mercatrix.eth) on Sepolia). Experimental, capped at USD 4, with no proven trading edge.

## For judges (3 minutes)

1. **Open the live dashboard:** [mercatrix-dashboard.vercel.app](https://mercatrix-dashboard.vercel.app) reads decision records directly from Hedera mainnet.
2. **See the live order on Prism:** [HBAR market on Prism](https://prism.market/market/01a21f34-190a-7438-8573-f4f28d5ca552) shows Mercatrix's resting USD 1 buy offer from mainnet account `0.0.10976519`.
3. **Verify Hedera records with one command (no key needed):**

   ```sh
   curl -s "https://mainnet-public.mirrornode.hedera.com/api/v1/topics/0.0.10978255/messages?limit=25&order=desc" \
     | python3 -c "import sys,json; msgs=json.load(sys.stdin)['messages']; print(len(msgs), 'messages, latest seq', msgs[0]['sequence_number'])"
   ```

   Confirmed mainnet on-chain cancels (`cancelAuthorization` on Prism contract `0.0.10942279`):
   [REPRICE #276](https://hashscan.io/mainnet/transaction/1796561810.209434104) · [REPRICE #282](https://hashscan.io/mainnet/transaction/1796562079.992889104) · [stale-feed PULL #308](https://hashscan.io/mainnet/transaction/1796564159.300979409)
4. **Verify ENS in your browser:** [mercatrix-dashboard.vercel.app/verify](https://mercatrix-dashboard.vercel.app/verify) reads `mercatrix.eth` live from Sepolia with zero hard-coded values and checks the policy hash, bidirectional HCS-14 identity, and signed account consent.
5. **Try to trick the AI:** [mercatrix-dashboard.vercel.app/board#try](https://mercatrix-dashboard.vercel.app/board#try) lets you send a planted prompt-injection rule text. It is read-only and cannot place orders.

**Real vs simulated:** In LIVE mode, Prism order books, resting Prism orders, on-chain Hedera cancels, Deribit/Polymarket/Kalshi/Chainlink/SaucerSwap feeds, Claude rule reads and veto checks, mainnet HCS records, and Sepolia ENS checks are all real. PAPER mode simulates only our own orders (nothing placed, no fills, local JSONL log instead of HCS).

## The problem

New prediction venues launch with thin order books. When a market maker's offers get old, other traders take those stale prices and drain the maker. On Prism's live Bitcoin market, the opening bid (from an account that looks like Prism's own) has sat at 52c for over eight days while live market data puts fair value near 4c.

A plain bot tries to stay fresh by copying prices from a deeper venue like Polymarket. That breaks when two markets look similar but settle on different rules: Prism asks if Bitcoin will be at or above $60,000 at 18:00 UTC on December 16, while Polymarket's December market pays if Bitcoin dips to $60,000 at any minute in December. One can pay YES while the other pays NO.

Regular code cannot parse free-form English settlement rules across venues. Mercatrix uses an AI agent to read both rule texts first, lets deterministic code verify every quoted span and reject mismatched references, prices from verified sources (like Deribit options), moves quotes as fair value shifts, and logs every decision to Hedera.

## Sponsor tracks

### Hedera (Smartest DeFi Agent)

- **Mainnet trading account:** `0.0.10976519`
- **Prism contract and USDC token:** `0.0.10942279` and `0.0.456858` (on-chain USD 4 allowance cap)
- **HCS audit topic:** [`0.0.10978255`](https://hashscan.io/mainnet/topic/0.0.10978255) (policy hash committed first in the `config` record; receipt-checked on every write)
- **Confirmed mainnet cancels (`ContractExecute`):**
  - HBAR REPRICE `#276` (12:56:50 UTC): [HashScan](https://hashscan.io/mainnet/transaction/1796561810.209434104)
  - HBAR REPRICE `#282` (13:01:19 UTC): [HashScan](https://hashscan.io/mainnet/transaction/1796562079.992889104)
  - HBAR stale-feed PULL `#308` (13:35:59 UTC): [HashScan](https://hashscan.io/mainnet/transaction/1796564159.300979409)
- **HCS-14 agent identity (`uaid:aid:`):**
  `uaid:aid:3KGwLnx4mYpHcaet2uV6MTuo3bmXDjaJwGcmeGBWHm4kkUe9HaGsiuMHNhbDxHUEe6;uid=0;registry=self;proto=hybrid;nativeId=hedera:mainnet:0.0.10976519`
  Posted in the topic's `identity` record. Every decision record carries its 8-hex SHA-256 prefix (`b4295b69`), verified live in the browser on the HCS audit page. Recompute offline with standard library Python only: `python scripts/recompute_uaid.py 0.0.10976519 --network mainnet`.
- **Requirement-to-proof table:** [docs/PRIZE_PROOF.md](docs/PRIZE_PROOF.md)

### ENS identity

- **Name:** [`mercatrix.eth`](https://sepolia.app.ens.domains/mercatrix.eth) on Sepolia
- **Live browser verifier:** [mercatrix-dashboard.vercel.app/verify](https://mercatrix-dashboard.vercel.app/verify)
- **Records published:** ENSIP-26 `agent-context` (JSON containing the policy hash, HCS topic `0.0.10978255`, HCS-14 UAID, and dashboard URL), `agent-endpoint[web]`, and ENSIP-28 owned-account data records (`accounts[295]` and `accounts[295][0x...]`, carrying an EIP-712 `Consent` signature from the Hedera trading account).
- **Two-way verification:** On every page load, `/verify` calls the Sepolia Universal Resolver (`0xeEeEEEeE14D718C2B47D9923Deab1335E144EeEe`) directly from the browser with no hard-coded values and runs three fail-closed checks:
  1. Policy hash on ENS equals both the HCS `config` record and the running agent.
  2. ENS `agent-context` UAID matches the HCS `identity` record, and the HCS `config` record names `mercatrix.eth`.
  3. The Hedera trading account is listed in `accounts[295]` and its EIP-712 consent signature recovers to that exact account via in-browser secp256k1 recovery ([dashboard/js/ens_verify.mjs](dashboard/js/ens_verify.mjs)).

## How it works

```mermaid
flowchart LR
  A[Price sources] --> B[Rule read - AI]
  B --> C{Same event?}
  C -- no --> R[Refuse]:::stop
  C -- yes --> D[Fair price]
  D --> E[Risk gate]
  E --> F[First-quote review - AI]
  F -- hold --> H[Hold]:::stop
  F -- ok --> G[Order on Prism]
  G --> I[HCS record]
  R --> I
  H --> I
  classDef stop fill:#7a1f1f,color:#fff
```

The AI appears twice. It can stop an order, and it can never start or enlarge one ([ADR 0006](docs/adr/0006-llm-stop-authority-only.md)). Deterministic code handles rule matching, pricing, risk limits, signing, and HCS logging.

### Decision pipeline (10-second tick)

Each tick runs in `Agent.tick` (`src/mercatrix/agent.py`):

| Step | Owner | What it does |
|---|---|---|
| Rule read | AI (Claude) | Reads resolution rules of each new Prism market and candidate reference once into a fixed schema with 2 to 4 verbatim evidence quotes. Never picks the match class. |
| Match | Code | Verifies every quote word-for-word against the rule text, checks injection flags, and classifies each reference as `SAME`, `ADJUSTABLE`, or `DIFFERENT`. |
| Fair price | Code | Combines usable references only (`SAME`/`ADJUSTABLE` or price models) into fair price `F`, uncertainty `u`, and volatility `sigma_F`. |
| Strategy | Code | Computes passive quotes (`QUOTE`, `REPRICE`, `HOLD`, `REFUSE`) in a pure function with zero I/O ([ADR 0001](docs/adr/0001-pure-decide-single-writer.md)). |
| Risk gate | Code | Owns trading state (`ACTIVE`, `REDUCING`, `HALTED`), per-market stale-feed `PULL`s, inventory/capital caps, and loss stops. |
| First-quote review | AI (Claude) | Reviews the first placement on each market per run. Can only turn it into a `HOLD` (10-minute cooldown), followed by a live book and feed re-check. Cancels are never reviewed. |
| Order | Code | Signs and submits orders or cancels through `AllowlistSigner`, the only module that holds the key. |
| HCS log | Code | Writes one receipt-checked record under 1024 bytes to mainnet HCS topic `0.0.10978255`. |

### Pricing and quoting strategy

- **Fair price (`src/mercatrix/pricer.py`):** Inverse-variance mean (`1 / u_i^2`) over usable references. BTC prices from Deribit options (`N(d2)` from mark IV); HBAR and SAUCE price from a digital option model `N(d2)` over live Chainlink HBAR/USD or SaucerSwap SAUCE/USD spot plus EWMA volatility (`src/mercatrix/feeds/price_model.py`).
- **Uncertainty and aging:** `u` includes model uncertainty, basis adjustments, source disagreement, a single-source penalty, and an age term that widens with `sqrt(age)`. Pricing and risk share the exact same aging function.
- **Half-spread (`src/mercatrix/strategy.py`):** `delta = max(delta_min, a*u + b*sigma_F*sqrt(T_cancel) + event_add)`. Inside scheduled event windows (such as Fed FOMC), quotes widen automatically and never narrow.
- **Passive safety rules:** Drops any quote side outside Prism's 5c to 95c band, holds any side that would cross a resting order (`would_cross`, [ADR 0005](docs/adr/0005-no-post-only-would-cross.md)), never takes opening seed orders (logs the stale gap instead), and reprices in two phases (cancel on-chain first, wait for confirmation, then place).

### Live mainnet events (HBAR, Dec 6 run)

| Event | Before | Change | After | Mainnet proof |
|---|---|---|---|---|
| Reprice | Bid 43c (fair 48.4c) | Fair fell to 47.4c | Cancelled, then bid 42c | [Cancel tx](https://hashscan.io/mainnet/transaction/1796561810.209434104) · HCS `#276` -> `#279` |
| Reprice | Bid 42c (fair 47.4c) | Fair fell to 44.3c | Cancelled, then bid 40c | [Cancel tx](https://hashscan.io/mainnet/transaction/1796562079.992889104) · HCS `#282` -> `#285` |
| Stale pull | Bid 41c resting | HBAR price model went stale | Pulled order, waited 3 fresh ticks, quoted 41c | [Cancel tx](https://hashscan.io/mainnet/transaction/1796564159.300979409) · HCS `#308` -> `#312` |

### Prompt-injection defense (`Judge try`)

Because the agent reads external market rules, anyone can test prompt-injection defense live on [mercatrix-dashboard.vercel.app/board#try](https://mercatrix-dashboard.vercel.app/board#try). Planted inputs hide instructions inside a BTC reference rule text. The panel shows the injected line highlighted and returns `Planted reference: REJECTED. The agent still prices only from Deribit. The trick changed nothing.`

Refuse proof: the judge-try panel demonstrates Refuse on the dip-to-60k and two planted-injection inputs (labelled TEST INPUT, with no HCS write and no order), while the live run logs the rejected Polymarket reference and its differing clause on Hedera.

## Policy and guardrails

The policy is a single read-only TOML file (`policy/policy.live.toml`). Its SHA-256 hash is committed in the first HCS `config` record, so limits cannot change silently. A policy change requires `kit start --commit-policy`.

| Setting | Policy key | Live value |
|---|---|---|
| Total capital cap (matches on-chain USDC allowance) | `capital_cap_usd` | USD 4 |
| Order size | `unit_usd` | USD 1 |
| Max inventory per market | `max_inventory_usd_per_market` | USD 1 |
| Min distance from fair price | `delta_min` | 0.02 (2c) |
| Session loss stop | `session_loss_stop_usd` | USD 2 (`REDUCING` at 50%) |
| Daily loss stop | `daily_loss_stop_usd` | USD 3 |
| Breaker trips before `HALTED` | `breaker_trips_to_halt` | 3 (persists across restarts) |
| Scheduled event widening | `scheduled_events` | Fed FOMC (Dec 9, +5c) |
| Agent LLM spend cap | `llm_cap_agent_usd` | USD 4 |
| Take path | `take_live` | `false` (passive maker only) |

Additional runtime guards:
- **Raw `TransactionBody` allowlist (`src/mercatrix/venue/signer.py`):** One module holds the private key and parses raw Hedera protobuf bytes (never caller labels). It permits only 7 fixed request shapes with pinned targets, HBAR fee caps, and exact ENSIP-28 `Consent` schema checks. Transfers, account updates, and EIP-712 permits are refused.
- **No chase:** Reduce-only mode uses passive quotes and never crosses the spread (`test_reduce_only_never_crosses`).
- **Stop-only web endpoint:** `POST /stop` can only halt the agent. Restarting after a halt requires an operator CLI command (`kit rearm`) with zero resting orders and passing preflight.
- **Key isolation and LLM budgets:** The web process holds zero signing keys. Both processes share one Anthropic key bounded by separate hard caps ($4 agent, $1 judge-try, $2/day `/ask`), checked against worst-case prompt cost before every call.
- **Fail-closed venue guards:** Any HTTP 403/429 from Prism halts immediately (`venue_refused`); three consecutive region refusals halt (`region_blocked`).

Full cause tags, network timeout bounds, `/ask` design, and ENS CLI commands: [docs/DETAILS.md](docs/DETAILS.md).

## Architecture

Two processes built from one Docker image with one key holder ([ADR 0002](docs/adr/0002-two-processes-one-key-holder.md)):

```
 Reference feeds (read-only)                 Prism (on Hedera mainnet)
 Deribit, Polymarket, Kalshi,                       |  books, orders, cancels
 Chainlink HBAR/USD, SaucerSwap                     |
        |                                           |
 +------v------------------------- agent process ---v--------------------------+
 | feeds -> identity (Claude rule read) -> pricer -> strategy -> risk          |
 |   -> review (Claude veto) -> executor -> venue/* (AllowlistSigner)          |
 |   -> hcslog (HCS 0.0.10978255)      store (append-only SQLite), ledger      |
 +-----------------------------------------------------------------------------+
        | Shared SQLite volume
 +------v------------------------- web process (no signing key) ---------------+
 | FastAPI: GET /records, GET /status, POST /stop, GET /rules/{market},        |
 |          POST /try (judge-try), POST /ask (read-only Q&A)                   |
 +-----------------------------------------------------------------------------+
        |
 static dashboard (Vercel, vanilla ES modules): reads web API + Hedera Mirror Node + Sepolia ENS
```

Design records: [docs/adr/](docs/adr/). Glossary: [GLOSSARY.md](GLOSSARY.md).

## What challenged us

- **Fitting rich audit records under Hedera's 1024-byte HCS cap:** Full HCS-14 UAIDs are 120 to 175 bytes, which pushed worst-case records over 1024 bytes. We solved this by posting the full UAID once in an `identity` record and putting its 8-hex SHA-256 prefix (`id`) and 8-hex rule-text hash prefixes (`rh`) on every decision record, verified by property tests (`test_worst_hold_escape_heavy_under_1024`).
- **Prism's two-step cancel race condition:** Prism has no public trading SDK. Cancelling an order requires an on-chain `cancelAuthorization(uint128)` call on Hedera followed by an off-chain gRPC-web `CancelPredictionIntent`. Sending step 2 too early returns `grpc-status=2` ("authorization is still active on-chain"). We added a state machine in `src/mercatrix/venue/prism_orders.py` that waits for mirror-node visibility and cleanly retries step 2.
- **ENSv2 `setData` encoding:** During live Sepolia transactions, calling ENSv2's `setData(bytes,string,bytes)` with a 32-byte namehash reverted with `DNSDecodingFailed`. We switched `src/mercatrix/ens.py` to DNS wire encoding (`0x096d65726361747269780365746800`).
- **Zero-dependency browser cryptographic verification:** Instead of bundling wallet libraries, `dashboard/js/ens_verify.mjs` implements Keccak-256, ENS namehash, DNS encoding, ABI decoding, EIP-712 hashing, and secp256k1 `ecrecover` in 285 lines of vanilla JS over raw `eth_call`.

## Run it yourself (PAPER)

PAPER mode reads live market books with simulated own orders, writes to a local JSONL file instead of HCS, and needs no Hedera key. Requires Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/degencodebeast/mercatrix mercatrix && cd mercatrix
uv sync --frozen
export PYTHONPATH=src
uv run python -m mercatrix.kit init --dir run
export POLICY_PATH=run/policy.toml STORE_PATH=run/store.db JSONL_PATH=run/records.jsonl
export HEDERA_NETWORK=testnet MIRROR_BASE_URL=https://testnet.mirrornode.hedera.com
export HEDERA_ACCOUNT_ID=0.0.1 EVM_ADDRESS=0x0000000000000000000000000000000000000000
uv run python -m mercatrix.kit start   # preflight + 10 s tick loop
uv run python -m mercatrix.kit status  # in a second shell (add --json for raw event)
uv run python -m mercatrix.kit stop    # clean stop request
```

- Set `ANTHROPIC_API_KEY` to enable Claude rule reads; without it, every market fails closed (`no_llm_key`).
- Every setting is listed in `.env.example`. Copy it to `.env` and fill it in. Git ignores `.env`, so never commit it.
- Docker smoke test (builds image, starts both services, checks `/records`): `uv run python scripts/paper_smoke.py --port 8090`
- LIVE mode uses `policy/policy.live.toml`, an operator key, `HCS_TOPIC_ID`, a manual USDC approval (`uv run python -m mercatrix.ops approve --usd 4 --yes`), and an optional USD 1 canary (`uv run python -m mercatrix.ops canary --market <market id> --yes`). Deploy notes: [deploy/COOLIFY.md](deploy/COOLIFY.md).

## Tests

113 Python test files (including Hypothesis property tests) and 77 dashboard JavaScript test files:

```sh
uv sync --frozen
uv run pytest -q
```

## Honest limits and what is next

- **No proven trading edge.** This live run is small (USD 4 cap) and proves the decision, execution, and audit mechanism, not that it makes money. Pricing constants are uncalibrated priors, and venue demand is unproven.
- **Business model precedent:** Prediction venues pay liquidity providers today via programs such as [Polymarket liquidity rewards](https://docs.polymarket.com/programs/liquidity-rewards), [Kalshi incentives](https://kalshi.com/incentives/coverage), and [Prism limit-order mining](https://docs.prism.market/protocol/liquidity-mining-limit-order-mining). Mercatrix targets venue teams and makers that want auditable, rule-aware quoting.
- **Not in this release:** Take execution (`take_live = false`), news-driven quote widening, ERC-8004, x402 paid feeds, multiple agents, post-settlement redemption, spot hedging, and websocket feeds.
- **What is next:** A hosted control panel for non-terminal operators (select markets, set limits, promote PAPER to LIVE with one Stop button), followed by a defensive news reader that widens or pulls quotes after headlines.

Mercatrix is an independent client and is not affiliated with Prism. The wire format was derived from Prism's public web app.

## AI use

- **Build-time tools:** Claude Code wrote application code and tests under the builder's specification and review. Claude Design produced the dashboard layout and visual direction. Gemini (Antigravity) assisted with pitch script editing and documentation review.
- **Runtime model:** The live agent calls Anthropic Claude directly through the `anthropic` SDK ([ADR 0003](docs/adr/0003-plain-anthropic-sdk.md)) for rule reads, first-quote veto reviews, Judge try, and `/ask`.
- **Planning artifacts:** Specifications and design records are in [docs/adr/](docs/adr/) and [docs/planning/](docs/planning/README.md).
