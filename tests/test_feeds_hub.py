"""R52 quote time source, R53 frozen venue time is stale (R30 rules), FeedHub bookkeeping."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from mercatrix.domain import Prob, RefKey, RefMarket, RefQuote, RefRequest, RefVenue, Usd
from mercatrix.feeds.hub import FeedError, FeedHub
from mercatrix.policy import Policy

T0 = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
KEY = RefKey(venue="deribit", market="BTC-18DEC26-60000-C", strike_or_bucket="60000")
REQ = RefRequest(key=KEY, target_time=T0 + timedelta(days=11), strike=60000.0)
P = Policy(mode="PAPER")


class FakeFeed:
    venue: RefVenue = "deribit"

    def __init__(self) -> None:
        self.venue_ts: datetime | None = T0
        self.ts_source = "venue"
        self.now = T0
        self.fail = False
        self.refreshes = 0
        self.quotes = 0

    def refresh(self) -> None:
        self.refreshes += 1
        if self.fail:
            raise FeedError("down")

    def markets(self) -> Sequence[RefMarket]:
        return []

    def quote(self, req: RefRequest) -> RefQuote:
        self.quotes += 1
        return RefQuote(req.key, Prob(0.3), Usd(10.0), self.now, self.venue_ts, self.ts_source)  # type: ignore[arg-type]


def at(feed: FakeFeed, hub: FeedHub, seconds: float) -> datetime:
    feed.now = T0 + timedelta(seconds=seconds)
    hub.poll([REQ])
    return feed.now


def test_poll_refreshes_once_per_feed_and_stores_latest() -> None:
    feed = FakeFeed()
    hub = FeedHub([feed])
    req2 = RefRequest(key=RefKey("deribit", "BTC-18DEC26-60000-P", "60000"), target_time=REQ.target_time, strike=60000.0)
    hub.poll([REQ, req2])
    assert feed.refreshes == 1 and feed.quotes == 2
    q = hub.latest(KEY)
    assert q is not None and q.key == KEY
    assert hub.latest(RefKey("deribit", "other", None)) is None


def test_ref_quote_frozen_venue_ts_is_stale() -> None:
    feed = FakeFeed()
    hub = FeedHub([feed])
    at(feed, hub, 0)
    assert not hub.is_stale(KEY, T0 + timedelta(seconds=60), P)
    # HTTP keeps answering with fresh read_at but the venue time never moves.
    for s in (30, 60, 90, 119):
        now = at(feed, hub, s)
        assert not hub.is_stale(KEY, now, P), s
    now = at(feed, hub, 121)
    assert hub.is_stale(KEY, now, P)
    assert hub.latest(KEY).read_at == now  # type: ignore[union-attr]  # read itself was fresh
    # A new venue time clears it.
    feed.venue_ts = T0 + timedelta(seconds=125)
    now = at(feed, hub, 130)
    assert not hub.is_stale(KEY, now, P)


def test_failed_read_is_stale_for_venue_time() -> None:
    feed = FakeFeed()
    hub = FeedHub([feed])
    at(feed, hub, 0)
    feed.fail = True
    hub.poll([REQ])
    assert hub.is_stale(KEY, T0 + timedelta(seconds=1), P)
    feed.fail = False
    feed.venue_ts = T0 + timedelta(seconds=5)
    now = at(feed, hub, 6)
    assert not hub.is_stale(KEY, now, P)


def test_local_ts_staleness() -> None:
    feed = FakeFeed()
    feed.venue_ts, feed.ts_source = None, "local"
    hub = FeedHub([feed])
    at(feed, hub, 0)
    # Fresh reads stay fresh although there is no venue time.
    for s in (60, 119, 240):
        now = at(feed, hub, s)
        assert not hub.is_stale(KEY, now, P), s
    # Reads fail: the last good read ages out after 120 s.
    feed.fail = True
    hub.poll([REQ])
    assert not hub.is_stale(KEY, T0 + timedelta(seconds=240 + 119), P)
    assert hub.is_stale(KEY, T0 + timedelta(seconds=240 + 121), P)


def test_no_quote_and_unknown_venue_are_stale() -> None:
    hub = FeedHub([FakeFeed()])
    assert hub.is_stale(KEY, T0, P)
    poly = RefRequest(RefKey("polymarket", "x", None), T0, None)
    hub.poll([poly])  # no feed for this venue: no crash
    assert hub.latest(poly.key) is None and hub.is_stale(poly.key, T0, P)
