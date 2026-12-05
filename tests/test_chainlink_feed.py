"""Chainlink HBAR/USD via Hashio JSON-RPC (R52): one request per call, hard timeout, venue time."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from mercatrix.feeds.chainlink import DECIMALS_SELECTOR, HBAR_USD_PROXY, LATEST_ROUND_SELECTOR, ChainlinkSpot
from mercatrix.feeds.hub import FeedError

NOW = datetime(2026, 12, 5, 10, 0, 5, tzinfo=UTC)
UPDATED = datetime(2026, 12, 5, 9, 30, 0, tzinfo=UTC)


def word(n: int) -> str:
    return (n % 2**256).to_bytes(32, "big").hex()


def round_data(answer: int, updated_at: int, round_id: int = 7) -> str:
    return "0x" + "".join(word(x) for x in (round_id, answer, updated_at - 5, updated_at, round_id))


def make(answer: int = 18_500_000, updated: int | None = None, decimals: int = 8, fail: str | None = None):  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    ts = int(UPDATED.timestamp()) if updated is None else updated

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if fail == "timeout":
            raise httpx.ConnectTimeout("slow", request=request)
        body = json.loads(request.content)
        assert isinstance(body, dict)  # one request per call: never a batch list
        if fail == "rpc":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32000}})
        data = body["params"][0]["data"]
        out = "0x" + word(decimals) if data == DECIMALS_SELECTOR else round_data(answer, ts)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": out})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return ChainlinkSpot(client, timeout_s=8.0, clock=lambda: NOW), seen


def test_hbar_usd_read_parses_answer_and_venue_time() -> None:
    spot, seen = make()
    r = spot.read()
    assert r.price_usd == pytest.approx(0.185)
    assert r.venue_ts == UPDATED and r.ts_source == "venue" and r.read_at == NOW
    first = json.loads(seen[-1].content)
    assert first["method"] == "eth_call"
    assert first["params"][0]["to"].lower() == HBAR_USD_PROXY.lower()
    assert first["params"][0]["data"] == LATEST_ROUND_SELECTOR
    assert first["params"][1] == "latest"
    assert seen[-1].extensions["timeout"]["read"] == 8.0


def test_decimals_read_once_then_cached_and_every_call_is_single() -> None:
    spot, seen = make(decimals=18, answer=185_000_000_000_000_000)
    assert spot.read().price_usd == pytest.approx(0.185)
    n = len(seen)
    spot.read()
    assert len(seen) == n + 1  # only latestRoundData again


@pytest.mark.parametrize(
    "kw", [{"answer": 0}, {"answer": -5}, {"updated": 0}, {"fail": "timeout"}, {"fail": "rpc"}]
)
def test_bad_reads_raise_feed_error(kw: dict) -> None:  # type: ignore[type-arg]
    spot, _ = make(**kw)
    with pytest.raises(FeedError):
        spot.read()


def test_short_result_raises() -> None:
    client = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "0x1234"})))
    with pytest.raises(FeedError):
        ChainlinkSpot(client, timeout_s=8.0, clock=lambda: NOW).read()
