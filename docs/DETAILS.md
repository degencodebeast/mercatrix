# Details

Moved from the README so the README stays short. Nothing here is new.

## Trading state cause tags

Trading state cause tags (`CauseTag` in `src/mercatrix/domain.py`): `operator_stop`, `stop_endpoint`, `session_loss`, `daily_loss`, `stale_reference`, `reconcile_mismatch`, `inventory_limit`, `breaker_escalation`, `preflight_fail`, `balance_mismatch`, `unknown_submit`, `shutdown`, `rearm`, `store_missing`, `take_rested`, `leave_orders`, `resting_after_cancel_all`, `cancel_not_working`, `hcs_config_failed`, `orders_left_at_exit`, `startup_read_failed`, `venue_refused`.

## Network time limits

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
<!-- TODO(13/B-ens): mercatrix.eth on Sepolia and a link to its records, after the final-run ENS steps. -->

## The AI role in full

> Mercatrix reads the rules of each new market the first time it sees them, and reviews its first quote on each market before it acts. The LLM can stop an order; it can never start or enlarge one.

We call the Anthropic SDK directly, so every refusal and schema failure is visible and fails closed ([ADR 0003](adr/0003-plain-anthropic-sdk.md), `src/mercatrix/llm.py`). With no `ANTHROPIC_API_KEY`, every rule read fails closed with code `no_llm_key` and every review is a Hold (`NoKeyRuleReader`, `NoKeyVetoReviewer` in `src/mercatrix/llm.py`).
