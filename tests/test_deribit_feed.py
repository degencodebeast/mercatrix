"""R52: Deribit IVs in one call, venue time, hard timeout. Recorded-shape fixture, MockTransport."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds.deribit import DeribitFeed
from mercatrix.feeds.hub import FeedError, FeedHub
from mercatrix.feeds.model import digital_prob
from mercatrix.policy import Policy
from mercatrix.walking_path import WALKING_REF_KEY, WALKING_REF_MARKET

FIXTURE = Path(__file__).parent / "fixtures" / "feeds" / "deribit_book_summary_btc.json"
NOW = datetime(2026, 12, 5, 10, 0, 5, tzinfo=UTC)
VENUE_TS = datetime(2026, 12, 5, 10, 0, 0, tzinfo=UTC)
TARGET = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
REQ = RefRequest(key=WALKING_REF_KEY, target_time=TARGET, strike=60000.0)


def make(body: dict | None = None, handler=None) -> tuple[DeribitFeed, list[httpx.Request]]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    payload = body if body is not None else json.loads(FIXTURE.read_text())

    def default(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler or default))
    return DeribitFeed(client, timeout_s=8.0, clock=lambda: NOW), seen


def test_quote_has_ts_source() -> None:
    feed, seen = make()
    feed.refresh()
    q = feed.quote(REQ)
    assert q.ts_source == "venue" and q.venue_ts == VENUE_TS and q.read_at == NOW
    # one call carries every instrument (R52); a second quote reuses it
    feed.quote(RefRequest(RefKey("deribit", "BTC-18DEC26-60000-P", "60000"), TARGET, 60000.0))
    assert len(seen) == 1
    assert seen[0].url.path == "/api/v2/public/get_book_summary_by_currency"
    assert dict(seen[0].url.params) == {"currency": "BTC", "kind": "option"}
    assert seen[0].method == "GET"


def test_quote_without_venue_time_is_local() -> None:
    body = json.loads(FIXTURE.read_text())
    del body["result"][0]["creation_timestamp"]
    feed, _ = make(body)
    feed.refresh()
    q = feed.quote(REQ)
    assert q.ts_source == "local" and q.venue_ts is None


def test_quote_value_is_digital_from_mark_iv() -> None:
    feed, _ = make()
    feed.refresh()
    q = feed.quote(REQ)
    t = (TARGET - NOW).total_seconds() / (365 * 24 * 3600)
    assert q.yes_prob == pytest.approx(digital_prob(48800.0, 60000.0, 0.525, t), abs=1e-12)
    assert 0.0 < q.yes_prob < 0.1
    assert q.depth_usd == pytest.approx(120.5 * 48800.0)


def test_hard_timeout_on_every_call() -> None:
    feed, seen = make()
    feed.refresh()
    assert seen[0].extensions["timeout"] == {"connect": 8.0, "read": 8.0, "write": 8.0, "pool": 8.0}


@pytest.mark.parametrize("kind", ["timeout", "http500", "badjson", "rpc_error", "shape"])
def test_failures_raise_feed_error(kind: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if kind == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if kind == "http500":
            return httpx.Response(500, text="x")
        if kind == "badjson":
            return httpx.Response(200, text="not json")
        if kind == "rpc_error":
            return httpx.Response(200, json={"error": {"code": 1, "message": "no"}})
        return httpx.Response(200, json={"result": {"oops": 1}})

    feed, _ = make(handler=handler)
    with pytest.raises(FeedError):
        feed.refresh()


def test_missing_instrument_or_iv_raises() -> None:
    feed, _ = make()
    feed.refresh()
    with pytest.raises(FeedError):
        feed.quote(RefRequest(RefKey("deribit", "BTC-18DEC26-99999-C", "99999"), TARGET, 99999.0))
    with pytest.raises(FeedError):  # mark_iv is null
        feed.quote(RefRequest(RefKey("deribit", "BTC-18DEC26-50000-C", "50000"), TARGET, 50000.0))
    fresh, _ = make()
    with pytest.raises(FeedError):  # never refreshed
        fresh.quote(REQ)


def test_markets_list_instruments_and_match_walking_fixture() -> None:
    feed, seen = make()
    ms = {m.key.market: m for m in feed.markets()}  # lazy first load
    assert len(seen) == 1 and set(ms) == {
        "BTC-18DEC26-60000-C", "BTC-18DEC26-60000-P", "BTC-18DEC26-50000-C",
    }
    walk = ms[WALKING_REF_KEY.market]
    assert walk.key == WALKING_REF_KEY and walk.venue == "deribit" and not walk.is_mirror
    assert walk.close_time == WALKING_REF_MARKET.close_time
    assert walk.rules_text == WALKING_REF_MARKET.rules_text
    assert "put" in ms["BTC-18DEC26-60000-P"].title.lower()


def test_markets_empty_when_first_load_fails() -> None:
    feed, _ = make(handler=lambda r: httpx.Response(503))
    assert feed.markets() == []


def test_through_hub_frozen_creation_timestamp_goes_stale() -> None:
    clock = [NOW]
    feed, _ = make()
    feed._clock = lambda: clock[0]  # type: ignore[attr-defined]
    hub = FeedHub([feed])
    hub.poll([REQ])
    clock[0] = NOW + timedelta(seconds=130)
    hub.poll([REQ])  # same creation_timestamp
    assert hub.is_stale(REQ.key, clock[0], Policy(mode="PAPER"))
