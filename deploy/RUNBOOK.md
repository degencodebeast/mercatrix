# Deploy runbook: PAPER first, then LIVE

This runbook puts Mercatrix on a Coolify host (services `agent` and `web`) and the dashboard on Vercel. It uses
[COOLIFY.md](COOLIFY.md) for the file layout. This file gives the order.

## Rules for this runbook

- Every step marked **BUILDER STEP** reaches outside this computer or changes a real account. Before each one, the builder
  says yes and writes one line to the ACTIONS.log: UTC time, session, action, target, the builder's yes. Write the line
  before the action. If the action fails, write a second line with the result.
- Nothing here holds a secret value. A name in capitals is a variable name. The builder types the value in the
  Coolify secret store or the Vercel settings, never in a file, a chat or a shell history.
- Every variable name below is read in the code. The source is given in the table in section A.
- Do not open, print or paste `.env`, key or token files.
- Do not retry after an HTTP 403 or an unknown result. Stop and report it.

## A. Variables and where the code reads them

| Variable | Service | Where the code reads it |
|---|---|---|
| `POLICY_PATH` | agent, web | `src/mercatrix/runtime.py` (`_COMMON`, `load_runtime`) |
| `STORE_PATH`, `JSONL_PATH` | agent, web | `runtime.py` (`_COMMON`); fixed in `docker-compose.yml` to `/data/...` |
| `HEDERA_NETWORK` (`mainnet` or `testnet`) | agent, web | `runtime.py` (`load_runtime`) |
| `MIRROR_BASE_URL` | agent, web | `runtime.py` (`_COMMON`) |
| `HEDERA_ACCOUNT_ID`, `EVM_ADDRESS` | agent | `runtime.py` (`_ROLE_REQUIRES`) |
| `HCS_TOPIC_ID` | agent (LIVE) | `runtime.py` (`_LIVE_REQUIRES`) |
| `ENS_NAME` | agent (optional) | `runtime.py` (`load_runtime`); passed to `agent` by `docker-compose.yml` with an empty default. Set `ENS_NAME` only after the B-ens steps. PAPER and LIVE both start without it. |
| `CORS_ORIGIN` | web | `runtime.py` (`_ROLE_REQUIRES`), used in `web.py` `make_app` |
| `FORWARDED_ALLOW_IPS` | web | read by uvicorn itself; required by `docker-compose.yml` |
| `WEB_PORT`, `WEB_HOST` | web | `web.py` `main`; the compose file sets `WEB_PORT=8000` |
| `HEDERA_OPERATOR_KEY` | agent (LIVE only) | `src/mercatrix/secrets.py` (`_READS`; PAPER never looks it up) |
| `ANTHROPIC_API_KEY` | agent, web | `secrets.py` (`_READS`) |
| `STOP_SECRET` | web | `secrets.py` (`_READS`); header `x-stop-secret` in `web.py` (`STOP_HEADER`) |
| `API_BASE_URL`, `HCS_TOPIC_ID`, `MIRROR_BASE_URL`, `MODE`, `REPO_URL`, `ENS_NAME`, `ENS_RPC_URL`, `ENS_UR_ADDRESS` | Vercel build | `dashboard/build-config.mjs` (public values, no secret) |

Dashboard `MODE` must be `PAPER` or `LIVE`. `MODE=LIVE` also needs `HCS_TOPIC_ID` or the build stops
(`build-config.mjs`). The agent takes its mode from the Policy file, not from a variable.

Fixed ids for LIVE (source: `policy/policy.live.toml`, and the builder's account setup):

- Trading account: `0.0.10976519` (mainnet).
- HCS topic: `0.0.10978255` (mainnet).
- Prism contract: `0.0.10942279` (`prism_contract_id`, `policy.live.toml:69`).
- USDC token: `0.0.456858` (`usdc_token_id`, `policy.live.toml:70`).

## B. Steps

### 1. Coolify project and deploy key (B7a)

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | Coolify project create + deploy key | project mercatrix on <coolify-host> | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first.**

1. In Coolify, create a project named `mercatrix` and add a resource of type Docker Compose.
2. Source: the repository. If the repository is public, choose the public source. If it is private, Coolify makes a
   deploy key: copy the public half and add it to the Git host as a read-only deploy key.
3. Build pack: Docker Compose. Compose file: `docker-compose.yml`. Branch: the release branch.
4. Do not add `ports:` and do not set a host port (`COOLIFY.md`, Project).
5. Do not press Deploy yet.

Expected: the resource shows two services, `agent` and `web`, and one volume `mercatrix-data`.

### 2. Secrets, PAPER first

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | Coolify secret entry PAPER | names only: POLICY_PATH, HEDERA_NETWORK, MIRROR_BASE_URL, HEDERA_ACCOUNT_ID, EVM_ADDRESS, ANTHROPIC_API_KEY, STOP_SECRET | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first.** The builder types each value in the Coolify
secret store. Do not paste a value into this file, a chat or a shell.

For PAPER set exactly these:

| Variable | Value |
|---|---|
| `POLICY_PATH` | `/app/policy/policy.paper.toml` |
| `HEDERA_NETWORK` | `testnet` |
| `MIRROR_BASE_URL` | `https://testnet.mirrornode.hedera.com` |
| `HEDERA_ACCOUNT_ID` | a placeholder account id the builder chooses, for example `0.0.1` (PAPER does no chain write) |
| `EVM_ADDRESS` | a placeholder address, for example the zero address (PAPER does no chain write) |
| `ANTHROPIC_API_KEY` | the builder's key. Without it every market is refused (fail closed). |
| `STOP_SECRET` | a new random string the builder makes |

Do not set `HEDERA_OPERATOR_KEY` and do not set `HCS_TOPIC_ID` for PAPER.

Expected: Coolify lists the variables with values hidden.

### 3. Domain, FORWARDED_ALLOW_IPS, CORS_ORIGIN

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | DNS record + Coolify domain + CORS_ORIGIN + FORWARDED_ALLOW_IPS | <api-domain> | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first** (DNS change and secret entry).

1. DNS: at the DNS provider, add an A record for `<api-domain>` that points to the Coolify host.
2. In Coolify, set the domain of the `web` service to `https://<api-domain>:8000`. The `:8000` is the internal
   port; visitors use HTTPS on 443 (`COOLIFY.md`, Domain).
3. Set `CORS_ORIGIN` to the dashboard origin, for example `https://<dashboard-domain>`. Scheme and host only, no
   path, no trailing slash. If the dashboard is not live yet, use the Vercel production URL you will get in step 5
   and come back to fix it.
4. Set `FORWARDED_ALLOW_IPS` to the address of the Coolify proxy as `web` sees it on the project network. Find it
   after the first start: in the `web` terminal, run `python -c "import socket; print(socket.gethostbyname('coolify-proxy'))"`
   if that name exists in the project network; otherwise read the proxy container address in the Coolify UI.
   Never use `*`. [I: the proxy container name differs by Coolify version; confirm in the UI.]

Expected: the domain shows a valid certificate after the first deploy.

### 4. PAPER deploy (B8) and the check

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | Coolify deploy PAPER | agent+web at <api-domain> | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first** (deploy).

1. Press Deploy. Wait for both services to be healthy. The `web` health check is `GET /status` and has a 120 s
   start period (`docker-compose.yml`).
2. Run the check from your own computer. It sends GET requests and one OPTIONS request only. It needs no key and no
   secret. The dashboard is not live yet, so leave out `--dashboard-url` for now:

```sh
uv run python scripts/post_deploy_check.py https://<api-domain> --mode PAPER \
  --cors-origin https://<dashboard-domain>
```

Expected: a table with PASS or INFO on every line (no FAIL) and the last line `ALL PASS`. The script exits 1 on any FAIL.

What each line proves:

- `status 200`, `status state`, `mode label`: `GET /status` answers and says `PAPER`. A body of `{"state": "starting"}` means the agent has not finished its first tick; wait and run again.
- `cors preflight`: the OPTIONS answer sends `access-control-allow-origin` equal to `CORS_ORIGIN`.
- `cors foreign origin refused`: a GET with another origin gets no `access-control-allow-origin` header.
- `status tick moves`: the `at` time stamp in `GET /status` changes within 30 s (`--wait` changes the time). The agent writes a status every tick, even when it only holds, so this proves the tick loop runs. This check can FAIL.
- `records present`, `records newest seq moves`: shown as INFO only, never FAIL. A PAPER agent that only holds may log no new record.

If a check fails, stop. Do not go on to step 5. See section C for rollback.

### 4b. FORWARDED_ALLOW_IPS check (two client IPs, separate limits)

The `/try` limit is 6 reads per visitor in 60 s (`RATE_MAX`, `RATE_WINDOW_S` in `src/mercatrix/trypanel.py`). The
check proves the limit follows the real visitor and not the proxy. `/try` is a POST, so the builder runs these
lines. **BUILDER STEP: needs the builder's yes and an ACTIONS.log line first.** The calls use a stored text, not a
live market, and they place no order (the panel has no order path).

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | POST /try x8 rate check from two networks | https://<api-domain>/try | yes: "<builder's words>"
```

Use two different networks: your computer on one network and a phone on mobile data (or a VPN exit).

```sh
# On network 1: send 7 requests. The 7th must answer 429.
for i in 1 2 3 4 5 6 7; do
  curl -s -o /dev/null -w "net1 request $i: %{http_code}\n" -X POST https://<api-domain>/try \
    -H 'content-type: application/json' -d '{"planted": "dip_to_60k"}'
done

# On network 2, right after: the FIRST request must answer 200, not 429.
curl -s -o /dev/null -w "net2 request 1: %{http_code}\n" -X POST https://<api-domain>/try \
  -H 'content-type: application/json' -d '{"planted": "dip_to_60k"}'
```

Pass: network 1 gets 429 on request 7 or earlier; network 2 gets 200 on its first request (503 means a public read
failed; wait and retry once). Fail: network 2 also gets 429. That means every visitor shares one address, so
`FORWARDED_ALLOW_IPS` is wrong. Fix it before you tell anyone the URL. Do not set it to `*`.

### 5. Vercel dashboard (B7b)

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | Vercel project + env + deploy | dashboard at <dashboard-domain> | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first** (account change and public deploy).

1. In Vercel, import the repository. Set Root Directory to `dashboard`. `dashboard/vercel.json` sets the build
   command `node build-config.mjs` and output directory `.`.
2. Set these Environment Variables (public values; none is a secret). Names are from `dashboard/build-config.mjs`:

| Variable | PAPER value |
|---|---|
| `API_BASE_URL` | `https://<api-domain>` |
| `MODE` | `PAPER` |
| `MIRROR_BASE_URL` | `https://testnet.mirrornode.hedera.com` |
| `HCS_TOPIC_ID` | empty in PAPER |
| `REPO_URL` | the public repository URL |
| `ENS_NAME`, `ENS_RPC_URL`, `ENS_UR_ADDRESS` | only if the builder uses the ENS panel; `ENS_UR_ADDRESS` has a default in the build file |

3. Deploy. Vercel gives a production URL. Add your own domain only if the builder wants one.
4. If this URL differs from the `CORS_ORIGIN` you set in step 3, change `CORS_ORIGIN` in Coolify and redeploy `web`.
5. Run the full check, now with the dashboard:

```sh
uv run python scripts/post_deploy_check.py https://<api-domain> --mode PAPER \
  --cors-origin https://<dashboard-domain> --dashboard-url https://<dashboard-domain>
```

Expected: `ALL PASS`, including `dashboard loads` and `dashboard config` (the page's `config.js` names the same
`API_BASE_URL` and `MODE`).

### 6. LIVE switch

Do this only when all of these are true. If one is not, stop.

- The B2, B4 and B5 steps are done, and the B6 canary passed:
  - B2: one Anthropic API key (`ANTHROPIC_API_KEY`), one workspace, console spend limit USD 10 (builder confirmed). Both `agent` and `web` read it through `secrets.py`.
  - B4: `python -m mercatrix.ops approve --usd 4 --yes` (`src/mercatrix/ops.py`).
  - B5: USDC top-up to about USD 4.40 in `0.0.10976519` (token `0.0.456858`), before the first mainnet start.
  - B6: `python -m mercatrix.ops canary --market <id> --yes` (`src/mercatrix/ops.py`).
- Every item of the pre-LIVE checklist (section D) passes.
- The builder said yes for this step.

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | Coolify LIVE switch: mainnet operator key entry + redeploy agent, web, dashboard | account <account-id-short> topic <topic-id> | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first** (secret entry, redeploy, first mainnet writes).

1. In Coolify, change these for LIVE. Keep every PAPER variable not listed here.

| Variable | LIVE value |
|---|---|
| `POLICY_PATH` | `/app/policy/policy.live.toml` |
| `HEDERA_NETWORK` | `mainnet` |
| `MIRROR_BASE_URL` | `https://mainnet-public.mirrornode.hedera.com` |
| `HEDERA_ACCOUNT_ID` | `0.0.10976519` |
| `EVM_ADDRESS` | the EVM address of `0.0.10976519` (read it from `GET https://mainnet-public.mirrornode.hedera.com/api/v1/accounts/0.0.10976519`, field `evm_address`) |
| `HCS_TOPIC_ID` | `0.0.10978255` |
| `HEDERA_OPERATOR_KEY` | the MAINNET key of `0.0.10976519`. The builder types it in the Coolify secret store, on `agent` only. Never use the testnet operator key. |

2. Change the Vercel variables: `MODE=LIVE`, `HCS_TOPIC_ID=0.0.10978255`, `MIRROR_BASE_URL=https://mainnet-public.mirrornode.hedera.com`. Redeploy the dashboard (the build needs a new run to write `config.js`).
3. Redeploy `agent` and `web` in Coolify. No rebuild is needed: both Policy files are in the image (`COOLIFY.md`).
4. The agent runs its preflight at start. Read the `agent` logs. A line that starts with FAIL names the failed check (secrets, key, hbar, usdc balance, allowance, topic). Fix that and redeploy. Do not work around it.
5. Run the check in LIVE mode:

```sh
uv run python scripts/post_deploy_check.py https://<api-domain> --mode LIVE \
  --cors-origin https://<dashboard-domain> --dashboard-url https://<dashboard-domain> \
  --topic-id 0.0.10978255 --mirror-base-url https://mainnet-public.mirrornode.hedera.com
```

Expected: `ALL PASS`. In LIVE, `GET /records` answers 404 on purpose (records are PAPER only), so that line shows as INFO
(`records route PAPER only`; expected, never a FAIL). `mirror topic newest message` shows the newest sequence number on the topic.

6. Open the topic on HashScan for mainnet: `https://hashscan.io/mainnet/topic/0.0.10978255`. The first message is the `config` record.

## C. Rollback

Use this when a LIVE check fails, when a halt cause is unclear, or when the builder says stop.

Write this line first (fill the angle brackets; no value of a secret, no full private ID):

```
<UTC> | <session> | Rollback to PAPER: kit stop + variable change + redeploy | agent+web+dashboard at <api-domain> | yes: "<builder's words>"
```

**BUILDER STEP: needs the builder's yes and an ACTIONS.log line first** (stop and redeploy). A stop of the agent
protects money, so if you are unsure, stop first and ask after.

1. Stop trading. In the Coolify terminal of the `agent` service, run `kit stop --reason "rollback"`. The agent applies it
   and cancels its orders. Wait for the agent log to show it stopped. (Alternative from outside: `POST /stop` with the
   header `x-stop-secret`. The builder runs it; it can only stop, never re-arm.)
2. In Coolify set `POLICY_PATH=/app/policy/policy.paper.toml`, `HEDERA_NETWORK=testnet`,
   `MIRROR_BASE_URL=https://testnet.mirrornode.hedera.com`. Remove `HEDERA_OPERATOR_KEY` and `HCS_TOPIC_ID` from `agent`.
3. In Vercel set `MODE=PAPER` and empty `HCS_TOPIC_ID`, then redeploy the dashboard.
4. Redeploy `agent` and `web`.
5. Run the PAPER check (step 4 of section B, with `--dashboard-url`). Expected: `ALL PASS`.
6. Read on HashScan (read-only, mainnet):
   - Topic `https://hashscan.io/mainnet/topic/0.0.10978255`: the last messages show why the agent stopped. A `config` record, then trading records, then the stop cause.
   - Account `https://hashscan.io/mainnet/account/0.0.10976519`: check for open orders' effects (token balances) and that no transaction is pending.
   - The allowance still stands at USD 4 until revoked. To revoke it, the builder sets the allowance to zero by hand. That is a separate yes.
7. The Prism UI or API is the place to confirm open orders are gone. Do not retry a cancel blind. An unknown cancel result is checked first on the mirror node (`src/mercatrix/venue/chain.py`, `submit` docstring).

After a halt in LIVE, restart needs a human re-arm: `kit rearm` in the `agent` terminal. It is a builder step.

## D. Pre-LIVE checklist (all read-only)

Run these from any shell. They are GET requests to the public mainnet mirror node. They need no key. The commands
use `curl` and `jq`. Write down each result.

**1. HBAR balance of `0.0.10976519`.** The LIVE preflight fails below `hbar_fee_budget` = 5.0 HBAR
(`policy/policy.live.toml:63`, check `hbar` in `src/mercatrix/preflight.py`). Needed: at least 25 HBAR before the LIVE switch. 25 HBAR [I]: controller value; the B6 canary measures the real cancel fee.
Reasons: the preflight floor is 5.0; a cancel (ContractExecute) needs the payer to hold at least the cancel max fee (5 HBAR) when it submits [I]; HCS writes cost HBAR too; the allowance costs up to 3 HBAR.

```sh
curl -s https://mainnet-public.mirrornode.hedera.com/api/v1/accounts/0.0.10976519 | jq '.balance.balance / 100000000'
```

Pass: the number (HBAR) is 25 or more.

**2. USDC balance of `0.0.10976519`.** About USD 4.40.

```sh
curl -s 'https://mainnet-public.mirrornode.hedera.com/api/v1/accounts/0.0.10976519/tokens?token.id=0.0.456858' \
  | jq '.tokens[0].balance / 1000000'
```

Pass: the number is about 4.40 (USDC has 6 decimals, `MICROS_PER_UNIT` in `src/mercatrix/domain.py`). Fail: `null`
(the account does not hold the token) or a number far from 4.40.

**3. Allowance of USD 4 to the Prism contract.** From `ops approve --usd 4 --yes` (B4).

```sh
curl -s 'https://mainnet-public.mirrornode.hedera.com/api/v1/accounts/0.0.10976519/allowances/tokens?spender.id=0.0.10942279&token.id=0.0.456858' \
  | jq '[.allowances[].amount] | add / 1000000'
```

Pass: the number is 4 (the cap is `capital_cap_usd = 4.0`). Fail: `null`, 0, or above 4.

**4. Topic `0.0.10978255` submit key equals the account key.** The topic must be locked to the trading account.

```sh
curl -s https://mainnet-public.mirrornode.hedera.com/api/v1/topics/0.0.10978255 | jq '.submit_key'
curl -s https://mainnet-public.mirrornode.hedera.com/api/v1/accounts/0.0.10976519 | jq '.key'
```

Pass: both print the same `_type` and the same `key` string. Fail: `submit_key` is `null` (anyone could write to the
topic) or the two `key` strings differ.

If any item fails, do not start step 6. Report the item, the command and the output.

## E. Builder steps in one list

1. Coolify project and deploy key (step 1).
2. Secret entry for PAPER (step 2).
3. DNS record, domain, `CORS_ORIGIN`, `FORWARDED_ALLOW_IPS` (step 3).
4. PAPER deploy (step 4).
5. The `/try` rate check from two networks (step 4b).
6. Vercel project and variables, dashboard deploy (step 5).
7. LIVE switch: secret entry of the mainnet key, redeploy of agent, web and dashboard (step 6).
8. Rollback: stop, variable changes, redeploy, re-arm (section C).

The read-only checks (`scripts/post_deploy_check.py`, section D) need no yes and no ACTIONS.log line.
