"""SaucerSwap SAUCE/USD spot from the latest candle (R52). Read-only, keyless public REST API."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from mercatrix.feeds._http import request_json
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.spot import SpotRead

BASE_URL = "https://api.saucerswap.finance"
SAUCE_TOKEN_ID = "0.0.731861"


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
        row = max(rows, key=lambda r: r.get("timestampSeconds", 0))
        price, ts = row.get("closeUsd"), row.get("timestampSeconds")
        if not isinstance(price, (int, float)) or price <= 0 or not isinstance(ts, (int, float)) or ts <= 0:
            raise FeedError("saucerswap: unusable candle")
        return SpotRead(float(price), self._clock(), datetime.fromtimestamp(ts, UTC), "venue")
