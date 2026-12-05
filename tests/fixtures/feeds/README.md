# Feed fixtures

Payload shapes follow the public docs of each service (Deribit `get_book_summary_by_currency`,
Chainlink `AggregatorV3Interface` over JSON-RPC `eth_call`, SaucerSwap `GET /tokens/prices/latest/{id}`).
The numbers are hand-made, not a market snapshot. Tests assert parsing, units and timestamps, never
live prices. No test calls the network.

Polymarket (ticket 8):

- `gamma_market_btc_dip_60k.json`, `gamma_market_fed_no_change.json`: the reply shape of Gamma
  `GET /markets?slug=...` (a list). The `question`, `slug` and `description` values are recorded
  public reads (2026-12-04). The `id`, `endDate` of the Fed market, `clobTokenIds` and
  `outcomePrices` are hand-made. `outcomes` and `clobTokenIds` are JSON strings inside JSON, as
  the live API sends them.
- `clob_book_fed_yes.json`: the reply shape of CLOB `GET /book?token_id=...`. Hand-made numbers.
  Bids ascend and asks descend, so the best level is the last element, as on the live API.
  `timestamp` is venue time in Unix milliseconds (2026-12-05T08:00:00Z).
