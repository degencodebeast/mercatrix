"""Every outside endpoint of the venue and chain adapters, in one place. Lane 1, ticket 3.

The mirror base URL in use comes from MIRROR_BASE_URL (RuntimeConfig, R110); the values here are the public
defaults and the link bases for operator output. No other module writes these hosts.
"""

from __future__ import annotations

from typing import Literal

Network = Literal["mainnet", "testnet"]

PRISM_BASE_URL = "https://prism.market"  # gRPC-web: POST <base>/<package.Service>/<Method> [E research 07]
PRISM_NET = "mainnet"  # Prism runs on Hedera mainnet only [E research 01]

MIRROR_BASE_URLS: dict[Network, str] = {
    "mainnet": "https://mainnet-public.mirrornode.hedera.com",
    "testnet": "https://testnet.mirrornode.hedera.com",
}

HASHIO_URLS: dict[Network, str] = {  # JSON-RPC relay; not used by the agent today
    "mainnet": "https://mainnet.hashio.io/api",
    "testnet": "https://testnet.hashio.io/api",
}

HASHSCAN_BASE_URL = "https://hashscan.io"


def hashscan_tx_link(network: Network, tx: str) -> str:
    return f"{HASHSCAN_BASE_URL}/{network}/transaction/{tx}"


def prism_market_link(market: str) -> str:
    return f"{PRISM_BASE_URL}/market/{market}"
