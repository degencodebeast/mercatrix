# Mercatrix

The market-making agent that reads the rules before it quotes.

Mercatrix is an open-source reference market maker for Prism. Run it yourself: start in PAPER on real markets with no money, then go LIVE. Use it as a starting point for your own strategy.

Thin books are the main problem of new prediction venues. Archer's venue gives new makers an open reference bot. Mercatrix can be that for Prism: a market maker any new maker can run, that reads the rules before it quotes and proves every decision on Hedera.

**Run status:** <!-- TODO(13): write "live on Hedera mainnet" here ONLY if the final run is LIVE with mainnet records; else keep PAPER. --> pending the live run. Until then, every result in this file comes from tests or PAPER mode.

Labels on every surface: **EXPERIMENTAL** and **NOT_PROVEN_EDGE**. No trading edge is proven.

Arbitrage between related markets assumes they settle on the same event. Mercatrix reads both rules first.

## Quick start

Dry run first: PAPER. PAPER uses live market books with simulated own orders and needs no key. The mode comes from the Policy file, not from a flag: `kit init` writes the PAPER template, and there is no `--paper` flag. You need Python 3.13 and [uv](https://docs.astral.sh/uv/). Details are in [Run your own (PAPER)](#run-your-own-paper).

1. Install.

   ```sh
   uv sync --frozen
   export PYTHONPATH=src
   ```

2. Write the PAPER Policy into `run/`.

   ```sh
   uv run python -m mercatrix.kit init --dir run
   ```

3. Point the agent at its files and a network.

   ```sh
   export POLICY_PATH=run/policy.toml STORE_PATH=run/store.db JSONL_PATH=run/records.jsonl
   export HEDERA_NETWORK=testnet MIRROR_BASE_URL=https://testnet.mirrornode.hedera.com
   export HEDERA_ACCOUNT_ID=0.0.1 EVM_ADDRESS=0x0000000000000000000000000000000000000000
   ```

4. Start the agent. It runs preflight, then the tick loop. Ctrl-C ends it. After you change the Policy file, run `kit start --commit-policy` once to write a new `config` record.

   ```sh
   uv run python -m mercatrix.kit start
   ```

5. In a second shell with the same env, read the newest status.

   ```sh
   uv run python -m mercatrix.kit status
   ```

6. Stop it. `--reason` is optional and is recorded with the request. After a runtime halt, `uv run python -m mercatrix.kit rearm` asks the agent to re-arm (a human decision).

   ```sh
   uv run python -m mercatrix.kit stop --reason "end of dry run"
   ```

7. Go LIVE only after a PAPER run you trust. LIVE needs a LIVE Policy file, `HCS_TOPIC_ID`, the operator key and a USDC allowance. Both `ops` commands act on YOUR account. Replace `<market id>` with a Prism market id. See [Run your own (PAPER)](#run-your-own-paper) and [deploy/COOLIFY.md](deploy/COOLIFY.md).

   ```sh
   uv run python -m mercatrix.ops approve --usd 4 --yes
   uv run python -m mercatrix.ops canary --market <market id> --yes
   ```

## How it works

Each tick moves a market through these steps, in the same order as the pipeline row on the dashboard. The LLM appears twice and can only stop an order. Details: [How the agent decides](#how-the-agent-decides).

```
price sources -> rule check (LLM) -> fair price -> risk gate -> LLM review -> order -> HCS record
```

## The problem

<!-- TODO(13): fill the age and the gap from the live venue_seed record (order age from `tk`, gap = |order price - F|), link the record and the mirror-node evidence. Never reuse "7 days" or "45c" if the record shows other values. -->
Problem line: pending the live run. Its form: "Prism's starting bid on BTC, likely its own seed, has sat about N days, Xc from the fair price. Nobody updates it. That is the job Mercatrix does." The words "likely its own seed" are an inference, not a fact. The mirror-node evidence link comes with the live run.

New prediction venues launch with thin books. Often one maker quotes, and its prices go stale. A plain market-making bot copies prices from a deeper venue. It cannot tell if that venue's market settles on the same event. Mercatrix is the market-making agent a Venue team runs on Hedera. It reads each market's rules, prices the market from deeper venues and decides when to quote, reprice, refuse or pull. It works inside limits that it commits and logs on Hedera.

## The AI role

> Mercatrix reads the rules of each new market the first time it sees them, and reviews its first quote on each market before it acts. The LLM can stop an order; it can never start or enlarge one.

Pattern name: the LLM has stop authority, never trade authority ([ADR 0006](docs/adr/0006-llm-stop-authority-only.md)).

We call the Anthropic SDK directly, so every refusal and schema failure is visible and fails closed ([ADR 0003](docs/adr/0003-plain-anthropic-sdk.md), `src/mercatrix/llm.py`). With no `ANTHROPIC_API_KEY`, every rule read fails closed with code `no_llm_key` and every review is a Hold (`NoKeyRuleReader`, `NoKeyVetoReviewer` in `src/mercatrix/llm.py`).

## Prize proof (summary)

The full table, one row per requirement with its proof link, is in [docs/PRIZE_PROOF.md](docs/PRIZE_PROOF.md).

| Requirement | Status | Proof |
|---|---|---|
| ETHGlobal: public repo, AI disclosed, video, live deployment, at most 3 partner prizes | Covered, links pending the live run | [docs/PRIZE_PROOF.md](docs/PRIZE_PROOF.md#ethglobal-rules) |
| Hedera: the agent decides and executes a DeFi action (a Prism order) | Pending the live run | [docs/PRIZE_PROOF.md](docs/PRIZE_PROOF.md#hedera-smartest-defi-agent-qualification) |
| Hedera: README with setup, architecture, how the agent decides | Covered | This file |
| Hedera extra points claimed: live data, guardrails, HCS audit trail, HCS-14 Agent ID | Code built; live links pending the live run | [docs/PRIZE_PROOF.md](docs/PRIZE_PROOF.md#hedera-extra-points) |
| Not claimed: ERC-8004, multiple agents, x402 paid data, news reader | Not claimed, with reasons | [docs/PRIZE_PROOF.md](docs/PRIZE_PROOF.md#not-claimed) |

Refuse proof: the Refuse results come from the judge-try panel (the dip-to-60k button and two planted-injection texts, each labelled TEST INPUT), which writes no HCS record and sends no order; the live run shows the Rejected reference with its clause; the live run had no Refuse record unless a new market brought one. <!-- TODO(13): if a new market brought a live Refuse record, link it here and in docs/PRIZE_PROOF.md. -->

## Agent ID (HCS-14)

<!-- TODO(13): the full mainnet UAID, the HashScan link of the `identity` record and https://hol.org/registry/api/v1/uaids/validate/<uaid> -->
Agent ID (UAID): pending the live run.

- The agent computes an HCS-14 `uaid:aid:` Agent ID in Python. The nativeId is the agent's Hedera account (`compute_uaid` in `src/mercatrix/hcslog.py`).
- The full UAID is in the `identity` record on the HCS topic, in `/status` and on the dashboard.
- Each Decision record and the `config` record carry `id`. This `id` is a short ref to the `identity` record, not the full UAID: the first 8 hex of sha256 of that UAID. A reader checks it against the `identity` record (`test_uaid_short_ref` in `tests/test_hcslog.py`).
- Recompute the UAID yourself with the standard library only: `python scripts/recompute_uaid.py <account id> --network mainnet` (`test_uaid_recompute`).
- In PAPER the Agent ID is `uaid:paper:<run id>`, never the `uaid:aid:` form (`test_paper_uaid_labelled`).

## How the agent decides

One tick runs every 10 seconds (`tick_s` in the Policy), in this order (`Agent.tick` in `src/mercatrix/agent.py`):

| Step | Who | What it does |
|---|---|---|
| Rule read | LLM | Reads the Resolution rules of each new Prism market and of each candidate reference market (code filters the candidates first), once per text. The model never picks the Match class. |
| Match | code | Checks each read and gives the Match class. A DIFFERENT reference becomes a Rejected reference; a market with no usable reference is refused. |
| Fair price | code | Prices only from SAME or ADJUSTABLE references, or from a Price model (HBAR, SAUCE). |
| Decide | code | Quote, Reprice, Hold, Refuse or Pull, from the fair price, the book and the Policy. |
| Risk gate | code | Owns the Trading state (ACTIVE, REDUCING, HALTED) and per-market Pulls. |
| LLM review | LLM | Reviews the first placement on each market per run. It can turn it into a Hold. Nothing else. |
| Order | code | Places or cancels Prism orders. Only the signer module holds the key. |
| HCS | code | Writes one record per Decision to one public HCS topic. |

A review that holds starts a 10-minute cooldown for that market (`review_cooldown`). A cancel is never reviewed, so a veto never delays a cancel (`src/mercatrix/review.py`).

Veto score: <!-- TODO(13): the score from scripts/veto_test.py (builder step, paid run under USD 0.20) --> pending the builder's veto test run.

## Architecture

Two processes, one image, one key holder ([ADR 0002](docs/adr/0002-two-processes-one-key-holder.md)).

```
 Reference venues (read only)               Prism (the Venue, on Hedera)
 Deribit, Polymarket, Kalshi,                      |  books, orders, cancels
 Chainlink HBAR/USD, SaucerSwap                    |
        |                                          |
 +------v------------------------ agent process ---v--------------------------+
 | feeds -> identity (LLM rule read) -> pricer -> strategy -> risk            |
 |   -> review (LLM veto) -> executor -> venue/* (signer: the only key)       |
 |   -> hcslog (one HCS topic)          store (SQLite, append-only), ledger   |
 +-----------------------------------------------------------------------------+
        | Store (shared volume)
 +------v------------------------ web process (no signing key) ---------------+
 | FastAPI: GET /records, GET /status, POST /stop, GET /rules/{market},       |
 |          POST /try (judge-try), POST /ask (ask the agent)                  |
 +-----------------------------------------------------------------------------+
        |
 dashboard (static site): reads the web API, and the HCS topic from the mirror node
```

Design records: [docs/adr/](docs/adr/). Terms: [GLOSSARY.md](GLOSSARY.md).

## Run your own (PAPER)

PAPER uses live market books with simulated own orders. It does not simulate fills. It writes records to a local JSONL file, not to HCS, and needs no key.

You need Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone <this repository> mercatrix && cd mercatrix
uv sync --frozen
export PYTHONPATH=src
uv run python -m mercatrix.kit init --dir run
export POLICY_PATH=run/policy.toml STORE_PATH=run/store.db JSONL_PATH=run/records.jsonl
export HEDERA_NETWORK=testnet MIRROR_BASE_URL=https://testnet.mirrornode.hedera.com
export HEDERA_ACCOUNT_ID=0.0.1 EVM_ADDRESS=0x0000000000000000000000000000000000000000
uv run python -m mercatrix.kit start      # preflight, then the tick loop; Ctrl-C to end
uv run python -m mercatrix.kit status     # in a second shell with the same env: a short summary (add --json for the raw event)
uv run python -m mercatrix.kit stop       # one stop request; the agent applies it
```

- `kit init` writes `run/policy.toml` read-only (mode 0444) from the PAPER template. It never signs and never touches the chain.
- Set `ANTHROPIC_API_KEY` to let the LLM read rules. Without it, every market is refused (fail closed).
- `tests/test_kit_paper_smoke.py` runs `init` then `start` for 3 ticks with recorded feeds. The `init`, `status` and `stop` lines above were also run as written in a clean copy of the repository. `start` reads live public feeds, so it was not run in that dry run.
- Docker route: `uv run python scripts/paper_smoke.py --port 8090` builds the image, starts both services, waits for 3 ticks and checks `GET /records`.

Before the first LIVE run, one small real order proves the path. `ops canary` places one USD 1 maker bid below the best bid on the market you name, then cancels it. It acts on YOUR account, so run it only in LIVE and only on purpose. Replace `<market id>` with a Prism market id:

```sh
uv run python -m mercatrix.ops canary --market <market id> --yes
```

Other kit commands: `kit rearm` (asks for a re-arm after a runtime halt) and `kit cash-adjust`. Inside the image, `kit` is on the PATH ([ADR 0008](docs/adr/0008-no-build-backend-python-m-entry-points.md)).

LIVE is the same code with `POLICY_PATH` set to `policy/policy.live.toml`. It also needs `HCS_TOPIC_ID`, the operator key and a USDC allowance that the operator approves by hand: `uv run python -m mercatrix.ops approve --usd 4 --yes`. Deploy notes: [deploy/COOLIFY.md](deploy/COOLIFY.md).

## Guardrails

The Policy is a read-only file. Its hash is the first HCS record (`config`), so a limit cannot change silently. A Policy change writes a new `config` record first (`kit start --commit-policy`). Values from `policy/policy.live.toml`:

| Limit | Value |
|---|---|
| USDC allowance to the Prism contract (on chain) | USD 4 (`capital_cap_usd`) |
| Inventory per market | USD 1 |
| Session loss stop | USD 2; REDUCING at 50% of it |
| Daily loss stop | USD 3 |
| Breaker trips before HALTED | 3 |
| LLM spend cap, agent | USD 4 |
| Take path | off (`take_live = false`): every Take candidate becomes a Hold |

- **Signer allowlist.** One module holds the key. It signs only seven fixed kinds, each with a fixed target, and refuses a transfer or an account update (`src/mercatrix/venue/signer.py`).
- **No chase.** Reduce-only uses passive quotes. The agent never crosses the spread to flatten a position (`test_reduce_only_never_crosses`).
- **Stop endpoint.** `POST /stop` can only stop. It has no re-arm or Policy route, so a leaked stop secret can only stop the agent. A human must approve a restart after a halt (`kit rearm`).
- **Leaked key.** The web process holds no signing key. Both processes use one Anthropic key, so a leak from `web` exposes the agent's LLM key too. The standard is one key per service; we accept the risk at hackathon scale, and the code spend buckets still cap the judge-try at USD 1 and cap `/ask` at USD 2 per UTC day. The builder set a USD 10 spend limit on the Anthropic account.
- **CORS.** The web API sends CORS headers only to `CORS_ORIGIN` (`test_cors_only_origin`). CORS is not an abuse guard; `/try` and `/ask` have their own rate and spend limits.
- **Shared host.** The agent runs on an existing shared host, not a dedicated host for a signing key. The standard is a dedicated host. We accept this because the allowance caps the on-chain loss at USD 4 ([ADR 0007](docs/adr/0007-shared-host-deviation.md)).

Trading state cause tags (`CauseTag` in `src/mercatrix/domain.py`): `operator_stop`, `stop_endpoint`, `session_loss`, `daily_loss`, `stale_reference`, `reconcile_mismatch`, `inventory_limit`, `breaker_escalation`, `preflight_fail`, `balance_mismatch`, `unknown_submit`, `shutdown`, `rearm`, `store_missing`, `take_rested`, `leave_orders`, `resting_after_cancel_all`, `cancel_not_working`, `hcs_config_failed`, `orders_left_at_exit`, `startup_read_failed`, `venue_refused`.

### Network time limits

- **Feeds.** Each feed call has one deadline (`net_timeout_s`, 8 s). It covers connect, TLS, read and write. DNS lookup and the wait for a free pooled connection are outside it, so a call can take about 2x the timeout under contention. Feeds ignore proxy env vars (`src/mercatrix/feeds/_http.py`).
- **LLM calls.** The veto review and the rule read each have one total deadline of 20 s over all SDK attempts, with the same rule: everything except DNS lookup and the pool wait is inside it. The LLM client also ignores proxy env vars (`src/mercatrix/llm.py`).

## Ask the agent

`POST /ask` answers a question about this agent's own public records. It is read-only: no order path and no tools. The model sees only public data (recent records, `/status`, the Policy and its hash) as data, never as instructions. Every record number it cites must be one it was given. An answer that cites a record it was not given, and every model failure, becomes a fixed "cannot answer" text. An answer with no record behind it shows "No record shows this." A visitor may ask 5 questions per window. It has its own spend bucket: USD 2 and 200 calls per UTC day, apart from the judge-try budget (`src/mercatrix/ask.py`).

## ENS identity

Built and checkable offline; the live name waits for the builder. <!-- TODO(13/B-ens): the live ENS name on Sepolia and a link to its records -->ENS name: pending the live run.

- The ENS name holds ENSIP-26 text records: `agent-context` (JSON with the UAID, the HCS topic, the Policy hash, the `config` record ref and the dashboard URL), `agent-endpoint[web]` and `description` (`src/mercatrix/ens.py`).
- An ENSIP-28 record lists the trading account, signed by the agent key.
- The HCS `config` record names the ENS name (`ENS_NAME`). This two-way link between ENS and HCS is our own link, not ENSIP-25.
- The dashboard runs three checks, each fail closed: Policy hash (ENS = HCS `config` = running), UAID, and account consent. The Python and the JavaScript checks share one test fixture.

Builder steps (nothing here sends a transaction):

1. Register the name on Sepolia with your own wallet.
2. `uv run python -m mercatrix.ens_cli text --name ... --uaid ... --topic ... --policy-hash ... --config-ref ... --dashboard ... --description ... --resolver ...` prints the records and the unsigned `setText` calldata. Send them with your own tool.
3. `uv run python -m mercatrix.ens_cli consent --name ... --account-evm ... --account-id ... --resolver ... --expires-at ... --sign` signs the ENSIP-28 consent (a key use) and prints the `setData` calldata.
4. Set `ENS_NAME` for the agent, and `ENS_NAME`, `ENS_RPC_URL` (a Sepolia RPC) and, if needed, `ENS_UR_ADDRESS` (the Universal Resolver; a default is built in) for the dashboard build.

## Measured

| What | Value | Source |
|---|---|---|
| Worst-case Decision record size | under 1024 B (the HCS message limit) | `test_worst_hold_escape_heavy_under_1024` (`tests/test_records.py`), `test_record_size_worst_case_refs` (`tests/test_pricer.py`) |
| `kit init` then `kit start`, 3 ticks, recorded feeds | under 1 s on a laptop | `test_paper_init_to_start_three_ticks` prints it |
| Ack and cancel latency on Prism, HCS record count | pending the live run | <!-- TODO(13): from the live run's records --> |

## The bug worth admitting

The first design put the full UAID in every Decision record. The full UAID is 120 to 175 bytes (`test_uaid_recompute`), and with it the worst-case records went over the 1024-byte HCS message limit. Records now carry `id`, an 8-hex short ref to the `identity` record, and the full UAID sits in that one record.

## Prior work

| | PolyAgents (ETHGlobal Cannes 2026) | Mercatrix |
|---|---|---|
| Where it quotes | Polymarket; Hedera is the log and payment layer | Prism, on Hedera |
| Fills | Simulated | PAPER: no fills; LIVE: real Prism orders <!-- TODO(13): link a live order --> |
| Fair price | Fixed spread with an LLM bias | From SAME or ADJUSTABLE references, or a Price model |
| Rule reading | None | LLM rule read and a code Match per reference |
| LLM authority | Decides direction and size | Stop only, never trade |
| HCS writes | Fire and forget | Receipt checked; a failed `config` write halts (`hcs_config_failed`) |

Source: our research notes on their public repository (github.com/Fbiondo00/PolyAgents), 2026-12-04, not re-checked. No code was copied.

## Who pays

Venues pay makers to quote today (research notes, 2026-12-04, not re-checked). Examples: Polymarket liquidity rewards (https://docs.polymarket.com/programs/liquidity-rewards), Kalshi incentive programs (https://kalshi.com/incentives/coverage) and Prism limit-order mining (https://docs.prism.market/protocol/liquidity-mining-limit-order-mining). Mercatrix is for the Venue team that wants committed quotes it can audit. No one pays for it yet.

## What is not proven

- No trading edge. A fill against a Seed account is not revenue and not edge.
- The pricer constants are uncalibrated priors.
- The LLM rule read can be wrong. A wrong read can refuse a good market; it cannot start an order.
- The live run is short and small (USD 4 cap). It shows the mechanism, not a business.

## Not in this release

- The Take path (`take_live = false`).
- A news reader.
- ERC-8004, x402 and multiple agents.
- Redeem after settlement, a hedge on a spot venue, websocket feeds.
- Free text paste in the judge-try panel.

Roadmap: other venues: not built.

Next: a hosted version for people who do not use a terminal: sign in, pick markets, set limits, start in PAPER, then LIVE, with one Stop button. Today the kit serves operators; the hosted version serves anyone who wants to market make on Prism.

After that: a news reader for event markets. Latency bots can take a stale quote seconds after a headline. Mercatrix's next step is the defence: a fast news reader that only pulls or widens quotes on event markets.

## AI use

<!-- TODO(13/builder): the share of the work for each tool, written by the builder. -->
- Claude Code wrote code and tests under the builder's spec and review. Share: pending the builder.
- Claude Design made the dashboard design. Share: pending the builder.
- GLM: pending the builder (state if used, and its share).
- At run time the agent calls Anthropic Claude for the rule read, the veto review, the judge-try and `/ask`.

<!-- TODO(13/builder): project description written by the builder by hand. -->
<!-- TODO(13/builder): Hedera submission validator result (hedera.dev/hedera-skills), saved in docs/. -->

## Tests

```sh
uv sync --frozen
uv run pytest -q
```
