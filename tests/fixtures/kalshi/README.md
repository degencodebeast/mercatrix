# Kalshi fixtures

Recorded public replies (keyless GET, 2026-12-05 about 10:30Z) from the Kalshi trade API v2:

- `markets_KXFEDDECISION-26DEC.json`: `GET /markets?event_ticker=KXFEDDECISION-26DEC&limit=20`.
- `orderbook_KXFEDDECISION-26DEC-H0.json`: `GET /markets/KXFEDDECISION-26DEC-H0/orderbook` (H0 = "Hike of 0bps" = no change).

The values are a snapshot, not live prices. No test calls the network. Book levels ascend, so the best level is the last one.
