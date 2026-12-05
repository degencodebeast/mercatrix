"""Chainlink HBAR/USD on Hedera mainnet, read through the Hashio JSON-RPC relay (R52).

One JSON-RPC object per HTTP call, never a batch. The proxy address is the one listed in Chainlink's
Hedera mainnet data feed directory; the decimals are read once from the contract and cached.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from itertools import count

import httpx

from mercatrix.feeds._http import parsing, request_json
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.spot import SpotRead
from mercatrix.venue.endpoints import HASHIO_URLS

HASHIO_URL = HASHIO_URLS["mainnet"]
HBAR_USD_PROXY = "0xAF685FB45C12b92b5054ccb9313e135525F9b5d5"
LATEST_ROUND_SELECTOR = "0xfeaf968c"  # latestRoundData()
DECIMALS_SELECTOR = "0x313ce567"  # decimals()


def _words(result: object, n: int) -> list[int]:
    if not isinstance(result, str) or not result.startswith("0x") or len(result) != 2 + 64 * n:
        raise FeedError("chainlink: unexpected eth_call result")
    with parsing("chainlink"):
        raw = bytes.fromhex(result[2:])
        return [int.from_bytes(raw[i * 32:(i + 1) * 32], "big", signed=True) for i in range(n)]


class ChainlinkSpot:
    def __init__(
        self,
        client: httpx.Client,
        timeout_s: float,
        url: str = HASHIO_URL,
        proxy: str = HBAR_USD_PROXY,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client, self._timeout_s, self._url, self._proxy, self._clock = client, timeout_s, url, proxy, clock
        self._decimals: int | None = None
        self._ids = count(1)

    def _call(self, data: str) -> object:
        rid = next(self._ids)
        body = request_json(
            self._client, "POST", self._url, self._timeout_s,
            json={"jsonrpc": "2.0", "id": rid, "method": "eth_call",
                  "params": [{"to": self._proxy, "data": data}, "latest"]},
        )
        if not isinstance(body, dict) or "error" in body or body.get("id") != rid:
            raise FeedError("chainlink: rpc error")
        return body.get("result")

    def read(self) -> SpotRead:
        if self._decimals is None:
            (dec,) = _words(self._call(DECIMALS_SELECTOR), 1)
            if not 0 <= dec <= 30:
                raise FeedError("chainlink: bad decimals")
            self._decimals = dec
        _round, answer, _started, updated_at, _answered = _words(self._call(LATEST_ROUND_SELECTOR), 5)
        if answer <= 0 or updated_at <= 0:
            raise FeedError("chainlink: invalid round")
        with parsing("chainlink"):
            return SpotRead(
                price_usd=answer / 10**self._decimals,
                read_at=self._clock(),
                venue_ts=datetime.fromtimestamp(updated_at, UTC),
                ts_source="venue",
            )
