# Coolify deploy notes (R85, R110)

Config is this file plus `docker-compose.yml`. Nothing here calls Coolify. The builder does the steps in the Coolify UI.

## Project

- Project "mercatrix", build pack Docker Compose, compose file `docker-compose.yml`. Coolify gives it its own network.
- One volume, `mercatrix-data`, mounted at `/data` in both services (Store, lock file, PAPER log). Same UID 10001 in both.
- No host port. Do not add `ports:`. Coolify's proxy reaches `web` on internal port 8000.

## Domain

- Set the domain of the `web` service to `https://<your-domain>:8000`. The `:8000` is the internal port; visitors use HTTPS on 443.
- The dashboard page (Vercel) calls this domain over HTTPS. Set `CORS_ORIGIN` to the dashboard origin.

## Environment (Coolify secret store, per service as the compose file lists them)

- Both: `POLICY_PATH`, `HEDERA_NETWORK`, `MIRROR_BASE_URL`, `ANTHROPIC_API_KEY`.
- `agent` only: `HEDERA_ACCOUNT_ID`, `EVM_ADDRESS`, `HCS_TOPIC_ID` (LIVE), `HEDERA_OPERATOR_KEY` (LIVE only: do not set it for PAPER; PAPER never reads it).
- `web` only: `CORS_ORIGIN`, `STOP_SECRET`, `FORWARDED_ALLOW_IPS`.
- PAPER is the default: `POLICY_PATH=/app/policy/policy.paper.toml`.
- LIVE: set `POLICY_PATH=/app/policy/policy.live.toml` and redeploy. No rebuild; both Policy files are in the image.

## FORWARDED_ALLOW_IPS (gate 11)

Set it to the address of the Coolify proxy as `web` sees it on the project network. Uvicorn then trusts the forwarded
headers from that address only, so the `/try` rate limit keys on the real visitor. Never use `*` and never trust a
raw X-Forwarded-For. After deploy, check: two requests from two different client IPs get separate limits.

## Health and stop

- `web` healthcheck is `GET /status` (200 with `{"state": "starting"}` until the agent's first tick, so it never fails before then).
- `agent` has `stop_grace_period: 90s`, longer than the cancel-all timeout (R114).

## Outbound network

The feeds use an explicit httpx transport, so they ignore `HTTPS_PROXY` (gate 07f). The Coolify host must allow
direct outbound HTTPS. If it needs a proxy, stop and tell the controller.
