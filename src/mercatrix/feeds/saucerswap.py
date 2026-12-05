"""SaucerSwap SAUCE/USD spot from the latest candle (R52). Read-only, keyless public REST API."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TypeGuard

import httpx

from mercatrix.feeds._http import parsing, request_json
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.spot import SpotRead

BASE_URL = "https://api.saucerswap.finance"
SAUCE_TOKEN_ID = "0.0.731861"


def _is_num(x: object) -> TypeGuard[int | float]:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class SaucerSwapSpot:
    def __init__(
        self,
        client: httpx.Client,
        timeout_s: float,
        token_id: str = SAUCE_TOKEN_ID,
        base_url: str = BASE_URL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client, self._timeout_s, self._token_id, self._base_url = client, timeout_s, token_id, base_url
        self._clock = clock

    def read(self) -> SpotRead:
        body = request_json(
            self._client, "GET", f"{self._base_url}/tokens/prices/latest/{self._token_id}", self._timeout_s,
            params={"interval": "FIVEMIN"},
        )
        rows = [r for r in body if isinstance(r, dict)] if isinstance(body, list) else []
        if not rows:
            raise FeedError("saucerswap: no candle")
        if not all(_is_num(r.get("timestampSeconds")) for r in rows):
            raise FeedError("saucerswap: candle with a non-numeric timestamp")  # a bad reply is stale
        row = max(rows, key=lambda r: r["timestampSeconds"])
        price, ts = row.get("closeUsd"), row["timestampSeconds"]
        if not _is_num(price) or price <= 0 or ts <= 0:
            raise FeedError("saucerswap: unusable candle")
        with parsing("saucerswap"):
            return SpotRead(float(price), self._clock(), datetime.fromtimestamp(ts, UTC), "venue")
