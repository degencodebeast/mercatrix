"""R132, R135 (ticket 7k): keyless Kalshi Fed H0 read, a second Fed source. Recorded public replies only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from test_feeds_make import router as feeds_router
from test_followups_09 import POLY_FED
from test_pricer import M, P, T0, TARGET, ident, quote
from test_strategy import STRAT, fair, usable, view
from test_strategy import P as SP

from mercatrix import pricer
from mercatrix.domain import (
    Decision,
    DecisionKind,
    FairPrice,
    MatchClass,
    Micros,
    Prob,
    QuotePair,
    RefKey,
    RefRequest,
    Usd,
)
from mercatrix.feeds.hub import FeedError, make_feeds
from mercatrix.feeds.kalshi import KALSHI_URL, KalshiFeed
from mercatrix.feeds.keys import KALSHI_FED_EVENT, KALSHI_FED_H0, dated_key, record_ref
from mercatrix.policy import Policy
from mercatrix.pricer import fair_price, record_extras
from mercatrix.records import encode

FX = Path(__file__).parent / "fixtures" / "kalshi"
NOW = datetime(2026, 12, 5, 10, 30, 5, tzinfo=UTC)
KALSHI_FED = RefKey("kalshi", KALSHI_FED_H0, None)
REQ = RefRequest(KALSHI_FED, datetime(2027, 1, 1, tzinfo=UTC), None)


def _book(no: list[list[str]], yes: list[list[str]]) -> dict[str, object]:
    return {"orderbook_fp": {"no_dollars": no, "yes_dollars": yes}}


def kalshi_router(request: httpx.Request, book: dict[str, object] | None = None) -> httpx.Response:
    if request.url.host == "api.elections.kalshi.com":
        assert request.method == "GET"
        if request.url.path.endswith("/markets"):
            assert request.url.params["event_ticker"] == KALSHI_FED_EVENT
            return httpx.Response(200, json=json.loads((FX / "markets_KXFEDDECISION-26DEC.json").read_text()))
        assert request.url.path.endswith(f"/markets/{KALSHI_FED_H0}/orderbook")
        return httpx.Response(200, json=book if book is not None else json.loads((FX / "orderbook_KXFEDDECISION-26DEC-H0.json").read_text()))
    return feeds_router(request)


def _feed(book: dict[str, object] | None = None) -> KalshiFeed:
    return KalshiFeed(httpx.Client(transport=httpx.MockTransport(lambda r: kalshi_router(r, book))), 5.0,
                      clock=lambda: NOW)


def test_kalshi_book_from_fixture() -> None:
    """R132: recorded H0 book (best YES bid 0.02, best NO bid 0.97) and rules from the markets reply."""
    feed = _feed()
    (m,) = feed.markets()
    assert m.venue == "kalshi" and m.key == KALSHI_FED and not m.is_mirror
    assert m.rules_text == "If the Federal Reserve does a Hike of 0bps on December 09, 2026, then the market resolves to Yes."
    assert m.close_time == datetime(2026, 12, 9, 18, 59, tzinfo=UTC)
    assert KALSHI_URL.startswith("https://") and feed.venue == "kalshi"
    feed.refresh()
    q = feed.quote(REQ)
    assert q.yes_prob == pytest.approx((0.02 + 0.03) / 2)
    assert q.model_u == pytest.approx(0.005)
    assert q.read_at == NOW and q.ts_source == "local" and q.venue_ts is None
    assert q.depth_usd == pytest.approx(0.02 * 550287.49 + 0.03 * 1222939.84)


def test_kalshi_yes_ask_from_no_bid() -> None:
    """R132: YES ask = 1 - best NO bid. The best level is the highest price, not the list position."""
    feed = _feed(_book(no=[["0.6000", "10"], ["0.5500", "99"], ["0.5000", "7"]],
                       yes=[["0.3800", "20"], ["0.3000", "5"]]))
    feed.refresh()
    q = feed.quote(REQ)
    assert q.yes_prob == pytest.approx((0.38 + 0.40) / 2)  # ask 1 - 0.60
    assert q.model_u == pytest.approx(0.01)
    assert q.depth_usd == pytest.approx(0.38 * 20 + 0.40 * 10)


@pytest.mark.parametrize("book", [
    _book(no=[["0.0100", "10"]], yes=[["0.0100", "10"]]),  # bid 0.01 / ask 0.99: spread 0.98
    _book(no=[["0.4000", "10"]], yes=[["0.4000", "10"]]),  # bid 0.40 / ask 0.60: spread 0.20 > 0.10
    _book(no=[["0.6000", "0"]], yes=[["0.3800", "10"]]),  # zero size on one side
    _book(no=[["0.6000", "10"]], yes=[["0.3800", "0.00"]]),
    _book(no=[], yes=[["0.3800", "10"]]),  # one-sided
    _book(no=[["0.6000", "10"]], yes=[]),
    _book(no=[["0.6500", "10"]], yes=[["0.4000", "10"]]),  # crossed: ask 0.35 <= bid 0.40
    _book(no=[["x", "10"]], yes=[["0.3800", "10"]]),  # bad number
    _book(no=[["1.2000", "10"]], yes=[["0.3800", "10"]]),  # out of range
])
def test_kalshi_wide_book_unusable(book: dict[str, object]) -> None:
    feed = _feed(book)
    feed.refresh()
    with pytest.raises(FeedError):
        feed.quote(REQ)


def test_kalshi_spread_at_limit_is_usable() -> None:
    feed = _feed(_book(no=[["0.5500", "10"]], yes=[["0.3500", "10"]]))  # ask 0.45, bid 0.35: spread 0.10
    feed.refresh()
    assert feed.quote(REQ).yes_prob == pytest.approx(0.40)


def test_kalshi_odd_replies_are_feed_errors() -> None:
    def down(r: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    feed = KalshiFeed(httpx.Client(transport=httpx.MockTransport(down)), 5.0, clock=lambda: NOW)
    assert feed.markets() == []
    with pytest.raises(FeedError):
        feed.refresh()
    for body in ({}, [], {"orderbook_fp": []}, {"orderbook_fp": {"no_dollars": "x", "yes_dollars": 3}}):
        f = _feed(body)  # type: ignore[arg-type]
        f.refresh()
        with pytest.raises(FeedError):
            f.quote(REQ)
    with pytest.raises(FeedError):
        _feed().quote(REQ)  # no read yet
    with pytest.raises(FeedError):
        _feed().quote(RefRequest(RefKey("polymarket", "x", None), TARGET, None))


def test_kalshi_feed_wired_in_make_feeds() -> None:
    hub = make_feeds(Policy(mode="PAPER"), None, transport=httpx.MockTransport(kalshi_router))  # type: ignore[arg-type]
    assert {m.key.market for m in hub.markets() if m.venue == "kalshi"} == {KALSHI_FED_H0}
    hub.poll([REQ])
    q = hub.latest(KALSHI_FED)
    assert q is not None and q.yes_prob == pytest.approx(0.025)


def test_fed_two_sources_tighter_u() -> None:
    """R132: Polymarket and Kalshi both usable and agreeing: two sources (no src1), u below the one-source u."""
    ids = [ident(POLY_FED, MatchClass.SAME), ident(KALSHI_FED, MatchClass.SAME)]
    poly = quote(POLY_FED, 0.026, model_u=0.01)
    kal = quote(KALSHI_FED, 0.025, model_u=0.005)
    both = fair_price(M, ids, [poly, kal], None, T0, P)
    only_poly = fair_price(M, ids[:1], [poly], None, T0, P)
    only_kal = fair_price(M, ids[1:], [kal], None, T0, P)
    assert both is not None and only_poly is not None and only_kal is not None
    assert set(both.sources) == {POLY_FED, KALSHI_FED}
    assert both.u < only_poly.u and both.u < only_kal.u
    assert "src1" not in record_extras(ids, both)
    assert record_extras(ids[:1], only_poly)["src1"] is True


def test_fed_record_size_with_two_refs() -> None:
    """R132, R6: the Fed record with both Fed refs (longest dated keys beside them) stays under 1024 bytes."""
    extra = [dated_key(RefKey("deribit", f"BTC-18DEC26-{600000 + i}-C", str(600000 + i)), TARGET) for i in range(2)]
    keys = [POLY_FED, KALSHI_FED, *extra]
    ids = [ident(k, MatchClass.SAME, vh="d" * 64, rh=f"{i}" * 64) for i, k in enumerate(keys)]
    f = FairPrice(M, Prob(0.2), Prob(0.03), 0.001, (POLY_FED, KALSHI_FED), T0)
    ex = record_extras(ids, f)
    assert ex["ref"] == [record_ref(POLY_FED), record_ref(KALSHI_FED)] and "src1" not in ex
    assert len(record_ref(KALSHI_FED)) <= 32
    for kind in DecisionKind:
        d = Decision(M, kind, "c" * 60, "x" * 200, "y" * 300, MatchClass.SAME, Prob(0.123456), Prob(0.0345678),
                     Prob(0.0456789), QuotePair(Micros(123_456), Micros(987_654), Usd(1.0)), None)
        raw = encode(d, "f" * 64, "uaid:paper:x", {"t": T0, "ri": "01a21f39", "rv": {"v": "proceed", "c": "z" * 60},
                                                  **ex})
        assert len(raw) < 1024, len(raw)


def test_kalshi_only_fed_market_holds() -> None:
    """F6, R135: a Fed market whose only reference is Kalshi H0 still Holds fed_side_unproven, no quote."""
    v = view(fair(0.97, src=KALSHI_FED), (usable(KALSHI_FED, MatchClass.SAME),))
    out = STRAT.decide(v, SP)
    assert [d.code for d in out] == ["fed_side_unproven"] and out[0].kind == DecisionKind.HOLD
    assert out[0].quote is None


def test_kalshi_h0_maps_through_the_one_fed_function() -> None:
    """R135: the Kalshi H0 quote goes through pricer.fed_yes_prob, the single mapping (no second one)."""
    kal = quote(KALSHI_FED, 0.97)
    assert pricer.fed_yes_prob("CHANGE", [kal]) == pytest.approx(0.03)
    assert pricer.fed_yes_prob("NO_CHANGE", [kal]) == pytest.approx(0.97)
