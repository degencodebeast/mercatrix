"""SaucerSwap SAUCE/USD spot from the latest candle (R52, R117 SAUCE venue)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds.hub import FeedError, FeedHub
from mercatrix.feeds.keys import dated_key
from mercatrix.feeds.model import EwmaVol
from mercatrix.feeds.price_model import PriceModelFeed
from mercatrix.feeds.saucerswap import SAUCE_TOKEN_ID, SaucerSwapSpot
from mercatrix.policy import Policy

FX = Path(__file__).parent / "fixtures" / "feeds" / "saucerswap_sauce_latest.json"
NOW = datetime(2026, 12, 5, 10, 0, 5, tzinfo=UTC)


def make(body: object = None, status: int = 200, timeout: bool = False):  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    payload = json.loads(FX.read_text()) if body is None else body

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if timeout:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(status, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return SaucerSwapSpot(client, timeout_s=8.0, clock=lambda: NOW), seen


def test_sauce_spot_reads_close_usd_and_candle_time() -> None:
    spot, seen = make()
    r = spot.read()
    assert r.price_usd == pytest.approx(0.00692)
    assert r.venue_ts == datetime.fromtimestamp(1796464740, UTC) and r.ts_source == "venue" and r.read_at == NOW
    assert len(seen) == 1 and seen[0].url.path == f"/tokens/prices/latest/{SAUCE_TOKEN_ID}"
    assert dict(seen[0].url.params) == {"interval": "FIVEMIN"}
    assert seen[0].extensions["timeout"]["read"] == 8.0


def test_sauce_spot_takes_newest_candle() -> None:
    rows = json.loads(FX.read_text())
    newer = dict(rows[0], closeUsd=0.0071, timestampSeconds=1796464800)
    spot, _ = make([newer, rows[0]])
    assert spot.read().price_usd == pytest.approx(0.0071)


@pytest.mark.parametrize("kw", [
    {"body": []}, {"body": {"x": 1}}, {"body": [{"closeUsd": 0, "timestampSeconds": 5}]},
    {"body": [{"closeUsd": 0.1}]}, {"status": 500}, {"timeout": True},
])
def test_sauce_bad_reads_raise(kw: dict) -> None:  # type: ignore[type-arg]
    spot, _ = make(**kw)
    with pytest.raises(FeedError):
        spot.read()


def test_sauce_price_model_end_to_end_with_stale() -> None:
    spot, _ = make()
    hub = FeedHub([PriceModelFeed("SAUCE", spot, EwmaVol(sigma0=0.7, halflife_s=3600.0, floor=0.05))])
    req = RefRequest(dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", "0.01"), NOW + timedelta(days=5)), NOW + timedelta(days=5), 0.01)
    hub.poll([req])
    q = hub.latest(req.key)
    assert q is not None and 0.0 < q.yes_prob < 0.5 and q.ts_source == "venue"
    assert hub.is_stale(req.key, NOW + timedelta(seconds=400), Policy(mode="PAPER"))  # candle time frozen past 360 s (R126)
