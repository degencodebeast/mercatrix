# Feed fixtures

Payload shapes follow the public docs of each service (Deribit `get_book_summary_by_currency`,
Chainlink `AggregatorV3Interface` over JSON-RPC `eth_call`, SaucerSwap `GET /tokens/prices/latest/{id}`).
The numbers are hand-made, not a market snapshot. Tests assert parsing, units and timestamps, never
live prices. No test calls the network.
