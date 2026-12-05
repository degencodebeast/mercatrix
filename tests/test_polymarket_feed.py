"""R87: keyless Polymarket Gamma read (rules + endDate) and the Fed YES mid from the CLOB book."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from test_feeds_make import gamma_reply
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
        assert request.url.params["slug"] in (DIP_60K_SLUG, FED_SLUG)
        return gamma_reply(request)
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
    """R87: recorded-shape CLOB book -> Fed YES mid (best bid = highest bid, best ask = lowest ask), venue time."""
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
    assert len(hits) == 3  # Fed: 1 query; dip-to-60k (closed): open query, then closed=true
    clock[0] = NOW + timedelta(minutes=31)
    feed.markets()
    assert len(hits) == 6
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


# --- gate 08, Sonnet half: closed markets, CLOB guard, parse edges -----------------------------------


def test_gamma_closed_market_found() -> None:
    """The dip-to-60k market is closed on Gamma (fixture closed: true). A slug query without `closed`
    returns [] for it (the router models that); the feed still finds its rules."""
    seen: list[dict[str, str]] = []

    def route(r: httpx.Request) -> httpx.Response:
        if r.url.host == "gamma-api.polymarket.com":
            seen.append(dict(r.url.params))
        return poly_router(r)

    dip = json.loads((FX / "gamma_market_btc_dip_60k.json").read_text())[0]
    assert dip["closed"] is True
    ms = {m.key.market: m for m in _feed(route).markets()}
    assert DIP_60K_SLUG in ms and FED_SLUG in ms
    assert {"slug": DIP_60K_SLUG, "closed": "true"} in seen


def _book(bid: tuple[str, str], ask: tuple[str, str]) -> dict[str, object]:
    return {"timestamp": "1796457600000", "bids": [{"price": bid[0], "size": bid[1]}],
            "asks": [{"price": ask[0], "size": ask[1]}]}


def _fed_quote(book: dict[str, object], **kw: object):  # type: ignore[no-untyped-def]
    feed = PolymarketFeed(httpx.Client(transport=httpx.MockTransport(lambda r: poly_router(r, book))), 5.0,
                          clock=lambda: NOW, **kw)  # type: ignore[arg-type]
    feed.refresh()
    return feed.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), NOW, None))


def test_wide_clob_spread_unusable() -> None:
    with pytest.raises(FeedError):
        _fed_quote(_book(("0.01", "100"), ("0.99", "100")))
    q = _fed_quote(_book(("0.48", "100"), ("0.52", "100")))
    assert q.yes_prob == pytest.approx(0.50)
    with pytest.raises(FeedError):  # the bound comes from the Policy value passed in
        _fed_quote(_book(("0.48", "100"), ("0.52", "100")), max_ref_spread=0.03)


def test_empty_side_unusable() -> None:
    for book in (_book(("0.48", "0"), ("0.52", "100")), _book(("0.48", "100"), ("0.52", "0")),
                 {"timestamp": "1796457600000", "bids": [], "asks": [{"price": "0.52", "size": "1"}]}):
        with pytest.raises(FeedError):
            _fed_quote(book)


def test_usable_clob_u_at_least_half_spread() -> None:
    q = _fed_quote(_book(("0.46", "100"), ("0.53", "100")))
    assert q.model_u is not None and q.model_u >= (0.53 - 0.46) / 2 - 1e-12


@pytest.mark.parametrize("px", [("0", "0.5"), ("0.5", "1"), ("-0.1", "0.5"), ("0.5", "1.2")])
def test_book_prices_strictly_inside_0_1(px: tuple[str, str]) -> None:
    with pytest.raises(FeedError):
        _fed_quote(_book((px[0], "10"), (px[1], "10")))


def test_row_slug_must_equal_requested_slug() -> None:
    def route(r: httpx.Request) -> httpx.Response:
        if r.url.host == "gamma-api.polymarket.com":  # the API ignores the filter and sends another market
            return httpx.Response(200, json=[{"slug": "other-market", "question": "q", "description": "rules",
                                              "endDate": "2026-12-31T12:00:00Z"}])
        return poly_router(r)

    assert _feed(route).markets() == []


def test_quote_checks_request_venue() -> None:
    feed = _feed()
    feed.refresh()
    with pytest.raises(FeedError):
        feed.quote(RefRequest(RefKey("kalshi", FED_SLUG, None), NOW, None))


def test_naive_end_date_rejected() -> None:
    def route(r: httpx.Request) -> httpx.Response:
        if r.url.host == "gamma-api.polymarket.com":
            return httpx.Response(200, json=[{"slug": r.url.params["slug"], "question": "q", "description": "rules",
                                              "endDate": "2026-12-31T12:00:00"}])
        return poly_router(r)

    assert all(m.close_time is None for m in _feed(route).markets())


def test_read_at_is_refresh_time_not_quote_time() -> None:
    clock = [NOW]
    feed = PolymarketFeed(httpx.Client(transport=httpx.MockTransport(poly_router)), 5.0, clock=lambda: clock[0])
    feed.refresh()
    clock[0] = NOW + timedelta(minutes=5)
    q = feed.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), NOW, None))
    assert q.read_at == NOW


def _poly_quote(book: dict[str, object]):  # type: ignore[no-untyped-def]
    feed = _feed(lambda r: poly_router(r, book))
    feed.refresh()
    return feed.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), datetime(2027, 1, 1, tzinfo=UTC), None))


def test_best_level_is_max_bid_min_ask_not_list_order() -> None:
    """Best bid is the highest bid price, best ask the lowest ask price, in any list order."""
    asc = {"bids": [{"price": "0.70", "size": "5"}, {"price": "0.80", "size": "5"}, {"price": "0.60", "size": "5"}],
           "asks": [{"price": "0.90", "size": "5"}, {"price": "0.82", "size": "5"}, {"price": "0.95", "size": "5"}],
           "timestamp": "1796457600000"}
    q = _poly_quote(asc)
    assert q.yes_prob == pytest.approx((0.80 + 0.82) / 2)
    rev = {"bids": list(reversed(asc["bids"])), "asks": list(reversed(asc["asks"])),  # type: ignore[call-overload]
           "timestamp": "1796457600000"}
    assert _poly_quote(rev).yes_prob == pytest.approx((0.80 + 0.82) / 2)
