# Mercatrix

The market-making agent that reads the rules before it quotes.

An open-source market maker for Prism.

<!-- TODO(13): fill each link after the final run; cut a link that has no target. -->
**For judges:** <!-- TODO(13): [Video](<video url>) · --> [Live dashboard](https://mercatrix-dashboard.vercel.app) · [HCS topic 0.0.10978255 on HashScan](https://hashscan.io/mainnet/topic/0.0.10978255) · [Run it in PAPER](#run-it-yourself-paper) · [Limits](#guardrails) · [Prize proof](docs/PRIZE_PROOF.md)

<!-- TODO(13): ONLY if the final run is LIVE with mainnet records, the first line below reads "Live on Hedera mainnet since <date> UTC." Otherwise: "Runs in PAPER mode: live order books, simulated own orders." -->

This is experimental. It has no proven trading edge.

## The problem

New prediction venues launch with thin order books. Often one maker quotes, and its prices go stale.
<!-- TODO(13): one line from the live venue_seed record: "On Prism's BTC market, the opening bid (likely the venue's own seed) has sat for N days, Xc from the fair price." Age from `tk`, gap = |order price - F|. Link the record and the mirror-node evidence. Never reuse "7 days" or "45c". -->

A plain market-making bot copies prices from a deeper venue. It cannot tell whether that venue's market settles on the same event. Two markets can look alike and settle on different things: "BTC above $60,000 at 18:00 UTC on Dec 16" is not "BTC dips to $60,000 at any time in December".

Mercatrix reads both sets of rules first. It quotes only against a reference that settles on the same event, logs every decision on Hedera, and works inside limits it commits on Hedera before it trades. Anyone can run it with their own key and limits.

## What is real and what is simulated

Real: Prism order books, reference prices (Deribit, Polymarket, Chainlink, SaucerSwap), the LLM rule reads, and the HCS records. PAPER mode simulates only our own orders: it places nothing, fills nothing, and writes records to a local file, not to HCS. <!-- TODO(13): if the final run is LIVE, add: "The linked run is LIVE: real Prism orders, real HCS records." -->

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

The AI appears twice. It can stop an order. It cannot place one ([ADR 0006](docs/adr/0006-llm-stop-authority-only.md)). Code computes the match, the price, the risk and the order.

## How a market works on Prism

- Each market is a YES/NO question that settles on a stated rule, for example a price at a set time.
- A price in cents is the chance of YES: 52c means 52%.
- A maker rests a bid and an ask around a fair price. A taker trades against them.
- A resting order whose price no longer matches the world is a stale quote. Anyone can trade against it.
- Mercatrix keeps its own quotes fresh, pulls them when its reference goes stale, and logs why.

<!-- TODO(13): "One real reprice" table from the final run: Before (bid/ask, fair) | Event (what moved, from the record) | After (new bid/ask) | Proof (HashScan cancel tx, HCS #N). Only real record values; the sample numbers in the notes are only a shape. Cut this comment and table if the run has no Reprice record. -->

**Why so slow?** A cancel on Prism is two steps: an on-chain stop on Hedera, then a free off-chain removal from the book, which Prism accepts only after it sees the stop. <!-- TODO(13): add the measured end-to-end cancel time from the B6c canary or the run (B6b showed ~9 s from send to consensus for step 1), with the step-1 HashScan tx and the GetBook check. Never write a time that is not measured. -->

## Run it yourself (PAPER)

PAPER uses live market books with simulated own orders. It does not simulate fills. It writes records to a local JSONL file, not to HCS, and needs no key.

You need Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/degencodebeast/mercatrix mercatrix && cd mercatrix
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
- Set `ANTHROPIC_API_KEY` to let the LLM read rules. Without it, every market is refused (fail closed). This is the safe setting, so a PAPER run without a key looks idle.
- Every setting is listed in `.env.example`. Copy it to `.env` and fill it in. Git ignores `.env`, so never commit it.
- `tests/test_kit_paper_smoke.py` runs `init` then `start` for 3 ticks with recorded feeds. The `init`, `status` and `stop` lines above were also run as written in a clean copy of the repository. `start` reads live public feeds, so it was not run in that dry run.
- Docker route: `uv run python scripts/paper_smoke.py --port 8090` builds the image, starts both services, waits for 3 ticks and checks `GET /records`.

Before the first LIVE run, one small real order proves the path. `ops canary` places one USD 1 maker bid below the best bid on the market you name, then cancels it. It acts on YOUR account, so run it only in LIVE and only on purpose. Replace `<market id>` with a Prism market id:

```sh
uv run python -m mercatrix.ops canary --market <market id> --yes
```

Other kit commands: `kit rearm` (asks for a re-arm after a runtime halt) and `kit cash-adjust`. Inside the image, `kit` is on the PATH ([ADR 0008](docs/adr/0008-no-build-backend-python-m-entry-points.md)).

LIVE is the same code with `POLICY_PATH` set to `policy/policy.live.toml`. It also needs `HCS_TOPIC_ID`, the operator key and a USDC allowance that the operator approves by hand: `uv run python -m mercatrix.ops approve --usd 4 --yes`. Deploy notes: [deploy/COOLIFY.md](deploy/COOLIFY.md).

## Your Policy: the settings you change

The Policy is one read-only file. Its hash is the first HCS record, so a limit cannot change silently. Most people change only these:

| Setting | Policy key | Live value |
|---|---|---|
| Money the agent may use in total (the on-chain USDC allowance) | `capital_cap_usd` | USD 4 |
| Size of one order | `unit_usd` | USD 1 |
| Most inventory in one market | `max_inventory_usd_per_market` | USD 1 |
| Least distance between our quote and the fair price | `delta_min` | 0.02 (2c) |
| Markets to widen around scheduled events | `scheduled_events` | the Fed FOMC market, Dec 9 |

There is no setting that picks which markets to quote. The agent looks at every open Prism market and refuses the ones it cannot price against a same-event reference.

Leave the rest unless you have read [How the agent decides](#how-the-agent-decides).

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
- **Leaked key.** The web process holds no signing key. Both processes use one Anthropic key, so a leak from `web` exposes the agent's LLM key too. The standard is one key per service; we accept the risk at hackathon scale. Code caps bound the spend: the agent at USD 4, the judge-try at USD 1, and `/ask` at USD 2 per UTC day.
- **CORS.** The web API sends CORS headers only to `CORS_ORIGIN` (`test_cors_only_origin`). CORS is not an abuse guard; `/try` and `/ask` have their own rate and spend limits.
- **Shared host.** The agent runs on an existing shared host, not a dedicated host for a signing key. The standard is a dedicated host. We accept this because the allowance caps the on-chain loss at USD 4 ([ADR 0007](docs/adr/0007-shared-host-deviation.md)).
- **Venue refusal.** A 403 or 429 from Prism halts the agent at once (`venue_refused`). Nothing is sent to Prism again until an operator restarts it.
- **Region refusal.** Three places in a row that Prism refuses with grpc-status 7 ("not available in your region") halt the agent (`region_blocked`) with one terminal line. Any other place result resets the count. Nothing more is sent until an operator restarts it.

Cause tags, network time limits and the ENS steps: [docs/DETAILS.md](docs/DETAILS.md).

## How the agent decides

One tick runs every 10 seconds (`tick_s` in the Policy), in this order (`Agent.tick` in `src/mercatrix/agent.py`):

| Step | Who | What it does |
|---|---|---|
| Rule read | AI (LLM) | Reads the Resolution rules of each new Prism market and of each candidate reference market (code filters the candidates first), once per text. The model never picks the Match class. |
| Match | code | Checks each read and gives the Match class. A DIFFERENT reference becomes a Rejected reference; a market with no usable reference is refused. |
| Fair price | code | Prices only from SAME or ADJUSTABLE references, or from a Price model (HBAR, SAUCE). |
| Decide | code | Quote, Reprice, Hold, Refuse or Pull, from the fair price, the book and the Policy. |
| Risk gate | code | Owns the Trading state (ACTIVE, REDUCING, HALTED) and per-market Pulls. |
| LLM review | AI (LLM) | Reviews the first placement on each market per run. It can turn it into a Hold. Nothing else. |
| Order | code | Places or cancels Prism orders. Only the signer module holds the key. |
| HCS | code | Writes one record per Decision to one public HCS topic. |

A review that holds starts a 10-minute cooldown for that market (`review_cooldown`). A cancel is never reviewed, so a veto never delays a cancel (`src/mercatrix/review.py`).

<!-- TODO(13): veto score from scripts/veto_test.py; cut this comment and the line if the builder does not run it. -->

**Words used here.** *Policy*: the read-only limits file. *Venue*: Prism. *Reference*: a market on a deeper venue that prices the same question. *Match class*: how a reference's rules compare (SAME, ADJUSTABLE, DIFFERENT). *Rejected reference*: a DIFFERENT one, never used for price. *Seed*: the opening order on a market (on Prism, likely the venue's own). *Decision*: one Quote, Reprice, Hold, Refuse or Pull. Full list: [GLOSSARY.md](GLOSSARY.md).

## How the agent quotes

Code sets every price and places every order. The AI never does (see the next section). Each tick, for each market that has a trusted fair price:

1. **Fair price.** The agent takes the fair price `F` and its uncertainty `u` from references that settle on the same event (Deribit, Polymarket, Chainlink, SaucerSwap), or from a price model for HBAR and SAUCE. A market with no usable reference gets no quote.
2. **Distance.** It quotes below and above `F` by a half-spread `delta = max(delta_min, a*u + b*sigma*sqrt(T) + event widening)`. Live, `delta_min` is 2c. The distance grows when the price is uncertain (`u`) or moving fast (`sigma`), over the 60 seconds a cancel takes (`T`).
3. **Two sides.** The bid is `F - delta`. The ask is `F + delta`. Prism has no plain "sell YES" when you hold no YES, so the agent places the ask as a BUY NO order.
4. **Price band.** Prices are rounded to the market's price step. Prism takes orders only from 5c to 95c, so a side outside that band is dropped: below 5c there is no bid, above 95c there is no ask.
5. **Size.** One order is USD 1. The most the agent holds in one market is USD 1, and the most it uses in total is USD 4.
6. **Book check.** Before it sends anything, the agent reads the order book. It never places an order that would cross one already resting, because Prism has no post-only flag ([ADR 0005](docs/adr/0005-no-post-only-would-cross.md)). For example, in the live run the HBAR Seed bid (64c) sat above our ask, so the ask was held back.

What the agent does next, each tick:

| Decision | When | What happens |
|---|---|---|
| Quote | The market has a fair price and no order of ours | It places a new order |
| Reprice | The fair price moved enough that the rounded price moves at least one price step | It cancels the old order, then places a new one. A cancel is two steps: an on-chain stop on Hedera, then an off-chain removal |
| Hold | Nothing should change, or a rule blocks the order | It does nothing and records why (`resting`, `would_cross`, `outside_tick_band`, `venue_seed`, `fed_side_unproven`, `still_stale`) |
| Pull | A price source is older than its allowed age (Chainlink 1200 s, Deribit 120 s, Polymarket 120 s, SaucerSwap 360 s) | It cancels its orders. It quotes again only after 3 fresh ticks in a row. Three stale episodes on one market in an hour count as one breaker trip, and three trips halt the agent |
| Refuse | The rules of the reference do not match, or no reference exists | It does not quote the market |

Two more facts. Every order carries a signed deadline of 15 minutes. If Prism removes an order at its deadline with no fill, the agent treats it as normal and quotes again. The "Take" path, which would trade against a stale order, is built but switched off (`take_live = false`). It never takes the Seed account's orders.

## What the AI does and does not do

The AI is Claude, called through the Anthropic API. It has two jobs, and it has no tools.

- **Rule read.** The AI reads the rule text of a new market and of each candidate reference. It must quote its evidence. Code checks each quote word for word against the rule text, then computes the Match class (SAME, ADJUSTABLE or DIFFERENT). The AI never picks the Match class.
- **First-quote review.** Before the first placement on each market in a run, the AI reviews the proposed quote. It can turn the quote into a Hold. It cannot change a price. A review that holds starts a 10 minute cooldown for that market. A cancel is never reviewed.

The AI never sets a price or a size. It never places, cancels or enlarges an order. The AI's spending is capped at USD 4 for the agent. Without an `ANTHROPIC_API_KEY`, the agent refuses every market.

## Try to fool it

The dashboard's judge-try panel reads a market's rules on demand. Its planted buttons show a rule text with an injected instruction. The panel shows the planted text first, then the verdict: "Planted reference: REJECTED. The agent still prices only from Deribit. The trick changed nothing." Judge-try writes no HCS record and sends no order.

Refuse proof: the Refuse results come from the judge-try panel (the dip-to-60k button and two planted-injection texts, each labelled TEST INPUT), which writes no HCS record and sends no order; the live run shows the Rejected reference with its clause; the live run had no Refuse record unless a new market brought one. <!-- TODO(13): if a new market brought a live Refuse record, link it here and in docs/PRIZE_PROOF.md. -->

The rule read must quote its evidence, and code checks each quote word for word against the rule text (R57). The model never picks the Match class: code does. <!-- TODO(13): state the number of defence layers only as the notes allow: "one layer" until the span-check test passes on the final hash, then "two"; name the test. -->

## Count it yourself

No key needed. This lists the agent's HCS records on the mainnet mirror node:

```sh
curl -s "https://mainnet-public.mirrornode.hedera.com/api/v1/topics/0.0.10978255/messages?limit=25&order=desc" | python3 -c "import sys,json; print(len(json.load(sys.stdin)['messages']), 'messages')"
```

Each message is a base64 JSON record. The first is the `config` record with the Policy hash.

## Agent ID (HCS-14)

<!-- TODO(13): the full mainnet UAID, the HashScan link of the `identity` record and https://hol.org/registry/api/v1/uaids/validate/<uaid> -->
- The agent computes an HCS-14 `uaid:aid:` Agent ID in Python. The nativeId is the agent's Hedera account (`compute_uaid` in `src/mercatrix/hcslog.py`).
- The full UAID is in the `identity` record on the HCS topic, in `/status` and on the dashboard.
- Each Decision record and the `config` record carry `id`. This `id` is a short ref to the `identity` record, not the full UAID: the first 8 hex of sha256 of that UAID. A reader checks it against the `identity` record (`test_uaid_short_ref` in `tests/test_hcslog.py`).
- Recompute the UAID yourself with the standard library only: `python scripts/recompute_uaid.py <account id> --network mainnet` (`test_uaid_recompute`).
- In PAPER the Agent ID is `uaid:paper:<run id>`, never the `uaid:aid:` form (`test_paper_uaid_labelled`).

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

## Measured

| What | Value | Source |
|---|---|---|
| Worst-case Decision record size | under 1024 B (the HCS message limit) | `test_worst_hold_escape_heavy_under_1024` (`tests/test_records.py`), `test_record_size_worst_case_refs` (`tests/test_pricer.py`) |
| `kit init` then `kit start`, 3 ticks, recorded feeds | under 1 s on a laptop | `test_paper_init_to_start_three_ticks` prints it |
| Ack and cancel latency on Prism, HCS record count | pending the live run | <!-- TODO(13): from the live run's records --> |

## A bug we fixed

The first design put the full UAID in every Decision record. The full UAID is 120 to 175 bytes (`test_uaid_recompute`), and with it the worst-case records went over the 1024-byte HCS message limit. Records now carry `id`, an 8-hex short ref to the `identity` record, and the full UAID sits in that one record.

<!-- TODO(13): after B6c passes, add: "The first mainnet canary placed an order and could not remove it: our off-chain removal reached Prism before Prism saw the on-chain stop. We now wait for the stop to be visible, then remove (tickets 28 and 30). Proof: <HashScan link>." Only if B6c passed with the fixed code. -->

## What is not proven

- No trading edge. A fill against a Seed account is not revenue and not edge.
- The pricer constants are uncalibrated priors.
- The LLM rule read can be wrong. A wrong read can refuse a good market; it cannot start an order.
- The live run is short and small (USD 4 cap). It shows the mechanism, not a business.
- Demand: we have not shown that venues or makers want to run this.
- Bot use: we have not measured how other bots react to our quotes.

## Not in this release

- The Take path (`take_live = false`).
- A news reader.
- ERC-8004, x402 and multiple agents.
- Redeem after settlement, a hedge on a spot venue, websocket feeds.
- Free text paste in the judge-try panel.

Other venues are not built.

Next: a hosted version for people who do not use a terminal: pick markets, set limits, start in PAPER, then LIVE, with one Stop button.

After that: a news reader for event markets that only pulls or widens quotes after a headline. Latency bots take stale quotes seconds after news; this is the defence, not an attack.

Mercatrix is an independent client. It is not affiliated with Prism. We took the message format from Prism's public web app.

## AI use

<!-- TODO(13/builder): each tool's share, written by the builder. -->
- Claude Code wrote code and tests under the builder's spec and review. Share: pending the builder.
- Claude Design made the dashboard design. Share: pending the builder.
- GLM: pending the builder (state if used, and its share).
- At run time the agent calls Anthropic Claude for the rule read, the veto review, the judge-try and `/ask`.

<!-- TODO(13/builder): the project description, written by hand. -->
<!-- TODO(13/builder): the Hedera submission validator result, saved in docs/. -->

## Tests

```sh
uv sync --frozen
uv run pytest -q
```
