---
name: verify
description: Drive the Mercatrix walking path the way a user does. Runs a PAPER agent on recorded fixtures (no network), serves GET /records, opens dashboard/index.html in a headless browser, saves one screenshot, and checks the PAPER label and the run id (`ri`) join. Use to prove a change works end to end, for ticket gates and the rehearsal.
---

# Verify: Mercatrix walking path

Surface: a web page (`dashboard/index.html`) over the FastAPI read API (`web.make_app`), fed by a PAPER agent that writes a JSONL record log. No Anthropic, Deribit, Chainlink, Polymarket or Hedera call is made: feeds use the recorded transport from `tests/walking_feeds.py`, and the clock is fake.

## Launch

One command starts, drives, captures and tears down:

```
UV_OFFLINE=1 UV_FROZEN=1 uv run python .claude/skills/verify/drive.py [--port 8090] [--out logs/verify] [--ticks 2]
```

Steps it runs: (1) refuse if the port is bound; (2) build the agent with `agent.build` on `policy/policy.paper.toml`, a temp Store and a temp JSONL, run `--ticks` ticks on a fake clock; (3) serve `make_app` plus `/` (the dashboard file, same origin so no CORS) with uvicorn on 127.0.0.1; (4) call `screenshot.py`; (5) check; (6) stop the server. Ready means the page rendered rows, not just that the port answers.

## Doctor

Read-only: `lsof -i :8090` must print nothing before a run and nothing after. Check a browser exists: `ls "/Applications/Google Chrome.app"` or set `CHROME_BIN`. Run `uv sync --frozen --offline` once if `.venv` is missing. Never copy a `.venv`.

## Drive

- Agent: `mercatrix.agent.build` then `startup()` then `run()`, with `clock`, `mono`, `wait` replaced (same pattern as `tests/test_run_loop.py`).
- API: `GET /records` returns `[{"seq", "rec"}]` in log order (PAPER only).
- Page: `/` loads `/records`, shows `#mode` (PAPER), `#run` (the config record `ri`), `#ph`, and one `<tr>` per decision record of that run in `#rows`.

## Screenshot helper (shared, L17)

```
python .claude/skills/verify/screenshot.py URL OUT.png [--dom OUT.html] [--size 1280,800]
```

Headless Chrome-family browser, own throwaway profile, virtual-time budget so `fetch` finishes. Ticket gates and the rehearsal call this script for every view; do not write a second one.

## Evidence

Output goes to `logs/verify/` (git-excluded; binary files are not committed): `dashboard.png` (the screenshot) and `dashboard.html` (rendered DOM). Pass bar, all must hold:

- records include one `config` and at least one decision record
- rendered DOM contains the `PAPER` label (screen honesty, L18)
- rendered DOM shows the config record's `ri` and a decision row

Read the PNG once yourself; a size check does not prove the page looks right.

## Cleanup

`drive.py` stops its own server and deletes its temp Store and JSONL. Afterwards confirm `lsof -i :8090` prints nothing. Evidence in `logs/verify/` stays. Never kill processes by name.

## Limits

Walking path only: one market, stub strategy. The real views come with the dashboard ticket; add one feature file per view under `features/`.
