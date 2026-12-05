"""R111, W-docker follow-up: GetMarkets decoded against the recorded public live reply (closes_at is Go time text)."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from pathlib import Path

import httpx

from mercatrix.domain import MarketId, Micros
from mercatrix.venue import prism_wire as w
from mercatrix.venue.prism_read import PrismReadHttp

FIX = Path(__file__).parent / "fixtures" / "r111"
TICK = Micros(10_000)
BTC60K = MarketId("01a21f39-d771-70ef-944d-5abc2cf85d99")


def _body() -> bytes:
    return base64.b64decode((FIX / "prism_getmarkets.grpcweb.b64").read_text())


def test_decode_markets_recorded_live_reply() -> None:
    markets = w.decode_markets(_body(), TICK)
    assert len(markets) == 12  # none paused in the capture
    by_id = {m.market: m for m in markets}
    btc = by_id[BTC60K]
    assert btc.title.startswith("Will Bitcoin (BTC) be at or above $60,000 on December 16")
    assert btc.closes_at == datetime(2026, 12, 16, 18, 0, tzinfo=UTC)  # Go time "2026-12-16 18:00:00 +0000 UTC"
    assert btc.rules_text and btc.tick == TICK
    assert min(m.closes_at for m in markets) == datetime(2026, 11, 12, 3, 0, tzinfo=UTC)


def test_prism_read_http_get_markets_on_recorded_reply() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        return httpx.Response(200, content=_body(), headers={"content-type": "application/grpc-web+proto"})

    read = PrismReadHttp(httpx.Client(base_url="https://prism.market", transport=httpx.MockTransport(handler)))
    assert len(read.get_markets()) == 12
    assert seen == [w.GET_MARKETS]  # 12 < the page size of 100: one request


def test_closes_at_forms_still_decode() -> None:
    """The older forms (ISO text, unix seconds, unix ms) keep working next to the Go time text."""
    t = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
    for v in (b"2026-12-16T18:00:00Z", int(t.timestamp()), int(t.timestamp() * 1000), b"2026-12-16 18:00:00 +0000 UTC"):
        assert w._closes_at(v) == t
