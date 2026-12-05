"""Low test gaps from the ticket 08 gate (test-only): ref keys, CLOB book edges, R57 span edges."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest
from identity_fakes import TEXTS, recorded
from test_polymarket_feed import FED_SLUG, FED_TOKEN, FX, poly_router

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds.hub import FeedError, make_feeds
from mercatrix.feeds.keys import key_text, record_ref, target_text
from mercatrix.feeds.polymarket import PolymarketFeed
from mercatrix.identity.rules import QUOTE_MIN_CHARS, check_read
from mercatrix.policy import Policy

NOW = datetime(2026, 12, 5, 8, 0, 5, tzinfo=UTC)
TS = "1796457600000"
FED_REQ = RefRequest(RefKey("polymarket", FED_SLUG, None), datetime(2027, 1, 1, tzinfo=UTC), None)


def _book(bid: object, ask: object, ts: object = TS, bid_size: str = "10", ask_size: str = "10") -> dict[str, object]:
    body: dict[str, object] = {"bids": [{"price": bid, "size": bid_size}] if bid is not None else [],
                               "asks": [{"price": ask, "size": ask_size}] if ask is not None else []}
    if ts is not None:
        body["timestamp"] = ts
    return body


def _feed(book: dict[str, object], max_spread: float = 0.10) -> PolymarketFeed:
    return PolymarketFeed(httpx.Client(transport=httpx.MockTransport(lambda r: poly_router(r, book))), 5.0,
                          clock=lambda: NOW, max_ref_spread=max_spread)  # type: ignore[arg-type]


def _quote(book: dict[str, object], max_spread: float = 0.10):  # type: ignore[no-untyped-def]
    feed = _feed(book, max_spread)
    feed.refresh()
    return feed.quote(FED_REQ)


# --- ref keys ---------------------------------------------------------------------------------


def test_record_ref_pins_venue_strike_and_twelve_hex() -> None:
    k = RefKey("price_model:SAUCE", "SAUCE-USD@2026-12-16T18:00Z", "0.0123456789")
    ref = record_ref(k)
    assert ref == f"price_model:SAUCE:{hashlib.sha256(key_text(k).encode()).hexdigest()[:12]}"
    assert len(ref) <= 30 and len(ref.rsplit(":", 1)[1]) == 12
    assert all(c in "0123456789abcdef" for c in ref.rsplit(":", 1)[1])
    other_strike = RefKey(k.venue, k.market, "0.0123456788")
    other_venue = RefKey("price_model:HBAR", k.market, k.strike_or_bucket)
    assert record_ref(other_strike).rsplit(":", 1)[1] != ref.rsplit(":", 1)[1]
    assert record_ref(other_venue).rsplit(":", 1)[1] != ref.rsplit(":", 1)[1]
    assert ref.startswith("price_model:SAUCE:")  # the venue is part of the short form


def test_target_text_converts_other_time_zones_to_utc() -> None:
    plus2 = timezone(timedelta(hours=2))
    assert target_text(datetime(2026, 12, 16, 20, 0, tzinfo=plus2)) == "2026-12-16T18:00Z"
    minus5 = timezone(timedelta(hours=-5))
    assert target_text(datetime(2026, 12, 16, 23, 30, tzinfo=minus5)) == "2026-12-17T04:30Z"


# --- CLOB book edges --------------------------------------------------------------------------


def test_clob_model_u_is_exactly_half_the_spread() -> None:
    q = _quote(_book("0.78", "0.84"))
    assert q.model_u == pytest.approx(0.03, abs=1e-12)
    assert q.yes_prob == pytest.approx(0.81, abs=1e-12)


def test_spread_equal_to_max_ref_spread_is_usable() -> None:
    assert _quote(_book("0.75", "0.85"), 0.10).yes_prob == pytest.approx(0.80)
    with pytest.raises(FeedError):
        _quote(_book("0.75", "0.86"), 0.10)  # one cent over


def test_hub_wires_max_ref_spread_from_policy() -> None:
    book = _book("0.78", "0.84")  # spread 0.06

    def hub(spread: float):  # type: ignore[no-untyped-def]
        p = Policy(mode="PAPER", max_ref_spread=spread)  # type: ignore[arg-type]
        h = make_feeds(p, None, transport=httpx.MockTransport(lambda r: poly_router(r, book)))  # type: ignore[arg-type]
        h.poll([FED_REQ])
        return h

    assert hub(0.05).latest(FED_REQ.key) is None  # tighter than the spread: unusable
    assert hub(0.07).latest(FED_REQ.key) is not None


@pytest.mark.parametrize("book", [
    _book("0.80", "0.82", ts="not-a-number"),  # bad CLOB timestamp
    _book("0.80", "0.82", ts="1e400"),
    {"bids": [{"size": "10"}], "asks": [{"price": "0.82", "size": "10"}], "timestamp": TS},  # level without price
    {"bids": [{"price": "0.80", "size": "10"}], "asks": [{"price": "0.82"}], "timestamp": TS},  # level without size
    _book("0.80", "0.80"),  # bid == ask
])
def test_unusable_clob_books(book: dict[str, object]) -> None:
    with pytest.raises(FeedError):
        _quote(book)


def test_gamma_description_must_be_a_string() -> None:
    rows = json.loads((FX / "gamma_market_fed_no_change.json").read_text())
    rows[0]["description"] = {"text": "rules"}

    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.host == "gamma-api.polymarket.com":
            return httpx.Response(200, json=rows if r.url.params.get("closed") != "true" else [])
        return poly_router(r)

    feed = PolymarketFeed(httpx.Client(transport=httpx.MockTransport(handler)), 5.0, slugs=(FED_SLUG,),
                          clock=lambda: NOW)
    assert feed.markets() == []
    assert FED_TOKEN  # the token exists; the market is dropped only for its description


# --- R57 span edges ---------------------------------------------------------------------------


def _gate(quotes: list[str], extra: str) -> list[str]:
    row = TEXTS["prism_btc_dec16"]
    base = recorded("prism_btc_dec16")
    return check_read(base.model_copy(update={"evidence_quotes": [base.evidence_quotes[0], *quotes]}),
                      row["title"], row["text"] + " " + extra)


def test_quote_length_boundary_is_twelve_chars() -> None:
    assert QUOTE_MIN_CHARS == 12
    twelve, eleven = "abcde fghijk", "abcde fghij"
    assert (len(twelve), len(eleven)) == (12, 11)
    assert _gate([twelve], f"{twelve} {eleven}") == []
    assert any("too short" in p for p in _gate([eleven], f"{twelve} {eleven}"))


def test_one_long_word_quote_is_rejected() -> None:
    word = "supercalifragilistic"  # 20 chars, one word
    assert any("too short" in p for p in _gate([word], word))


@pytest.mark.parametrize(("period", "ok"), [("2026-09", True), ("2026-01", True), ("2026-10", True),
                                            ("2026-12", True), ("2026-00", False), ("2026-13", False)])
def test_reference_period_month_range(period: str, ok: bool) -> None:
    row = TEXTS["prism_fed_dec"]
    read = recorded("prism_fed_dec").model_copy(update={"reference_period": period})
    problems = check_read(read, row["title"], row["text"])
    assert ("reference_period is not YYYY-MM" not in problems) is ok
