# PAPER records table

The dashboard page lists one row per Decision record of the latest run, labelled PAPER.

## Sub-features

- Mode label (`#mode`): the word PAPER; nothing looks live.
- Run id (`#run`): the `ri` of the latest `config` record; rows join on `ri` only.
- Policy hash prefix (`#ph`).
- Decision rows (`#rows`): seq, time, kind, market, code, F (c), why.

## How to get to it (user POV)

Open `/` on the web server (or `dashboard/index.html?api=<base>`). The page fetches `/records` once.

## Driving it with headless Chrome

`uv run python .claude/skills/verify/drive.py` runs the whole journey and writes `logs/verify/dashboard.png`. Pass: DOM holds `PAPER`, the `ri`, and at least one `<tr><td>`.

## Gotchas

- With no agent run the log is empty; the page shows "no config record yet" and the check fails (correct).
- In LIVE mode `/records` returns 404; the page shows the HTTP status.
- The dashboard file is served by `drive.py` at `/`; `make_app` itself has no static route yet.
