"""R87: keyless Polymarket Gamma read (rules + endDate) and the Fed YES mid from the CLOB book."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from test_feeds_make import router as feeds_router

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds.hub import FeedError, make_feeds
from mercatrix.feeds.polymarket import CLOB_URL, DIP_60K_SLUG, FED_SLUG, GAMMA_URL, PolymarketFeed
from mercatrix.policy import Policy

FX = Path(__file__).parent / "fixtures" / "feeds"
FED_TOKEN = json.loads(json.loads((FX / "gamma_market_fed_no_change.json").read_text())[0]["clobTokenIds"])[0]
NOW = datetime(2026, 12, 5, 8, 0, 5, tzinfo=UTC)


def poly_router(request: httpx.Request, book: dict[str, object] | None = None) -> httpx.Response:
    if request.url.host == "gamma-api.polymarket.com":
        assert request.url.path == "/markets"
        slug = request.url.params["slug"]
        name = {DIP_60K_SLUG: "gamma_market_btc_dip_60k.json", FED_SLUG: "gamma_market_fed_no_change.json"}[slug]
        return httpx.Response(200, json=json.loads((FX / name).read_text()))
    if request.url.host == "clob.polymarket.com":
        assert request.url.path == "/book"
        if request.url.params["token_id"] != FED_TOKEN:
            return httpx.Response(200, json={"bids": [], "asks": [], "timestamp": "1796457600000"})
        return httpx.Response(200, json=book or json.loads((FX / "clob_book_fed_yes.json").read_text()))
    return feeds_router(request)


def _feed(handler=poly_router) -> PolymarketFeed:  # type: ignore[no-untyped-def]
    return PolymarketFeed(httpx.Client(transport=httpx.MockTransport(handler)), 5.0, clock=lambda: NOW)


def test_gamma_markets_rules_and_end_date() -> None:
    ms = {m.key.market: m for m in _feed().markets()}
    assert set(ms) == {DIP_60K_SLUG, FED_SLUG}
    dip = ms[DIP_60K_SLUG]
    assert dip.venue == "polymarket" and dip.key == RefKey("polymarket", DIP_60K_SLUG, None)
    assert dip.title == "Will Bitcoin dip to $60,000 in December?"
    assert dip.rules_text.startswith('This market will immediately resolve to "Yes" if any Binance 1 minute candle')
    assert dip.close_time == datetime(2027, 1, 1, 5, 0, tzinfo=UTC)
    assert ms[FED_SLUG].close_time == datetime(2026, 12, 9, tzinfo=UTC)
    assert not dip.is_mirror


def test_fed_clob_mid_from_fixture() -> None:
    """R87: recorded-shape CLOB book -> Fed YES mid (best bid and ask are the LAST levels), venue time."""
    feed = _feed()
    feed.refresh()
    q = feed.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), datetime(2027, 1, 1, tzinfo=UTC), None))
    assert q.yes_prob == pytest.approx((0.80 + 0.82) / 2)
    assert q.ts_source == "venue"
    assert q.venue_ts == datetime(2026, 12, 5, 8, 0, tzinfo=UTC)
    assert q.read_at == NOW
    assert q.depth_usd == pytest.approx(0.80 * 350 + 0.82 * 410)


def test_fed_feed_wired_in_make_feeds() -> None:
    hub = make_feeds(Policy(mode="PAPER"), None, transport=httpx.MockTransport(poly_router))  # type: ignore[arg-type]
    assert {m.key.market for m in hub.markets() if m.venue == "polymarket"} == {DIP_60K_SLUG, FED_SLUG}
    key = RefKey("polymarket", FED_SLUG, None)
    hub.poll([RefRequest(key, datetime(2027, 1, 1, tzinfo=UTC), None)])
    q = hub.latest(key)
    assert q is not None and q.yes_prob == pytest.approx(0.81)


@pytest.mark.parametrize(
    "book",
    [
        {"bids": [], "asks": [{"price": "0.82", "size": "10"}], "timestamp": "1796457600000"},  # one-sided
        {"bids": [{"price": "0.85", "size": "10"}], "asks": [{"price": "0.82", "size": "10"}],
         "timestamp": "1796457600000"},  # crossed
        {"bids": [{"price": "x", "size": "10"}], "asks": [{"price": "0.82", "size": "10"}]},  # bad number
    ],
)
def test_no_usable_book_is_feed_error(book: dict[str, object]) -> None:
    feed = _feed(lambda r: poly_router(r, book))
    feed.refresh()
    with pytest.raises(FeedError):
        feed.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), datetime(2027, 1, 1, tzinfo=UTC), None))


def test_gamma_down_gives_no_markets_and_refresh_fails() -> None:
    def down(r: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    feed = _feed(down)
    assert feed.markets() == []
    with pytest.raises(FeedError):
        feed.refresh()


def test_gamma_reread_after_metadata_refresh() -> None:
    hits: list[str] = []
    clock = [NOW]

    def count(r: httpx.Request) -> httpx.Response:
        if r.url.host == "gamma-api.polymarket.com":
            hits.append(r.url.params["slug"])
        return poly_router(r)

    feed = PolymarketFeed(httpx.Client(transport=httpx.MockTransport(count)), 5.0, clock=lambda: clock[0],
                          metadata_refresh=timedelta(minutes=30))
    feed.markets()
    feed.markets()
    assert len(hits) == 2
    clock[0] = NOW + timedelta(minutes=31)
    feed.markets()
    assert len(hits) == 4
    assert GAMMA_URL.startswith("https://") and CLOB_URL.startswith("https://")


# --- gate 08 B2: no non-FeedError escapes the feed or FeedHub ---------------------------------------


def _gamma(clob_ids: object, book: dict[str, object] | None = None) -> httpx.Client:
    def route(req: httpx.Request) -> httpx.Response:
        if req.url.host == "gamma-api.polymarket.com":
            slug = req.url.params["slug"]
            return httpx.Response(200, json=[{"slug": slug, "question": "q", "description": "rules",
                                              "endDate": "2026-12-31T12:00:00Z",
                                              "outcomes": '["Yes","No"]', "clobTokenIds": clob_ids}])
        return httpx.Response(200, json=book or {})

    return httpx.Client(transport=httpx.MockTransport(route))


def test_gamma_dict_token_ids_no_crash() -> None:
    from mercatrix.feeds.hub import FeedHub

    hub = FeedHub([PolymarketFeed(_gamma('{"a":"1"}'), 1.0)])
    assert {m.key.market for m in hub.markets()} == {DIP_60K_SLUG, FED_SLUG}  # rules still usable
    key = RefKey("polymarket", DIP_60K_SLUG, None)
    hub.poll([RefRequest(key, NOW, None)])  # no YES token: that key fails, nothing raises
    assert hub.latest(key) is None


@pytest.mark.parametrize("ts", ["99999999999999999999", "-99999999999999999999", "1e400", "nan"])
def test_clob_huge_timestamp_no_crash(ts: str) -> None:
    from mercatrix.feeds.hub import FeedHub

    book = {"timestamp": ts, "bids": [{"price": "0.4", "size": "10"}], "asks": [{"price": "0.6", "size": "10"}]}
    hub = FeedHub([PolymarketFeed(_gamma('["1","2"]', book), 1.0)])
    key = RefKey("polymarket", DIP_60K_SLUG, None)
    hub.poll([RefRequest(key, NOW, None)])
    assert hub.is_stale(key, NOW, Policy(mode="PAPER"))  # a bad venue time is not a usable quote


@pytest.mark.parametrize("bad", [None, 7, "x", [1, 2], {"bids": "x", "asks": {"a": 1}}, {"bids": [None]}])
def test_bad_book_shapes_are_feed_errors(bad: object) -> None:
    def route(req: httpx.Request) -> httpx.Response:
        if req.url.host == "clob.polymarket.com":
            return httpx.Response(200, json=bad)
        return poly_router(req)

    feed = _feed(route)
    feed.refresh()
    with pytest.raises(FeedError):
        feed.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), NOW, None))
