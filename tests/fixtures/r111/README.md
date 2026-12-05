# R111 fixtures (recorded public replies)

Captured Sat 2026-12-05 ~06:22 UTC with read-only requests: GETs to the public Hedera mirror nodes and one POST to Prism's public `GetBook` read endpoint. No key, no signature, no account change. Ticket 03 reads these files and never calls the network (spec R111).

| File | Source |
|---|---|
| `mirror_mainnet_account.json` | mainnet `GET /api/v1/accounts/0.0.10976519` (`key._type`, balance, `links.next`) |
| `mirror_mainnet_account_tokens_usdc.json` | mainnet `GET /api/v1/accounts/0.0.10976519/tokens?token.id=0.0.456858` |
| `mirror_mainnet_allowances_tokens.json` | mainnet `GET /api/v1/accounts/0.0.10976519/allowances/tokens` (spender 0.0.10942279) |
| `mirror_testnet_topic_messages_page1.json` | testnet `GET /api/v1/topics/0.0.11735488/messages?limit=1&order=asc` (one message, `links.next` set) |
| `mirror_testnet_topic_messages_page2.json` | the `links.next` of page 1 (empty, `next` null: end of paging) |
| `prism_getbook_btc60k.grpcweb.b64` | Prism `clob.ClobPublic/GetBook`, BTC >= 60k Dec 16 market, depth 50; base64 text (the hooks refuse binary files) |
| `prism_getmarkets.grpcweb.b64` | Prism `api.ApiServicePublic/GetMarkets`, limit 100 offset 0, no login, captured Sat 2026-12-05 ~14:30 UTC (12 markets; closes_at is Go time text). The ids in it are public contract, token and market ids; no account of ours |

Values are a snapshot: tests assert parsing and paging, not live balances.
