"""Ticket 26 part A (agent side): /status carries the top 10 book levels per open market and the newest reference quote per
venue, from reads the tick ALREADY made. No new read. Optional fields at the END of Status; a display field never stops a tick."""

from __future__ import annotations

import base64
import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from test_status_ages import _bad_slots
from test_tick import NOW, _build, use_hold_strategy
from walking_feeds import use_recorded_feeds

from mercatrix.agent import BOOK_LEVELS, book_levels
from mercatrix.domain import Book, BookOrder, IntentId, MarketId, Micros, Shares, Status
from mercatrix.feeds.hub import FeedHub
from mercatrix.venue import prism_wire as w
from mercatrix.venue.prism_read import PrismReadError
from mercatrix.walking_path import WALKING_MARKET

FIX = Path(__file__).parent / "fixtures" / "r111"
M = str(WALKING_MARKET)


def recorded_book(market: MarketId = WALKING_MARKET) -> Book:
    body = base64.b64decode((FIX / "prism_getbook_btc60k.grpcweb.b64").read_text())
    return w.decode_book(market, body, NOW)


class BookRead:
    """Delegates every read to the real one but answers GetBook with a fixed Book (or an error)."""

    def __init__(self, inner: Any, book: Book | None) -> None:
        self._inner, self._book = inner, book

    def get_book(self, market: MarketId) -> Book:
        if self._book is None:
            raise PrismReadError("GetBook: HTTP 500")
        return self._book

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def test_status_new_fields_are_last_and_optional() -> None:
    fields = dataclasses.fields(Status)
    assert [f.name for f in fields[-3:-1]] == ["books", "ref_prices"]  # ticket 32 added holding_usd after them
    assert fields[-4].name == "loss_today_usd"
    assert all(f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING for f in fields[-4:])


def test_book_levels_top_ten_in_yes_cents_and_usd() -> None:
    out = book_levels(recorded_book())
    assert out is not None
    assert BOOK_LEVELS == 10
    assert len(out["bids"]) == 10 and len(out["asks"]) == 10  # the recorded book has 12 bids and 10 asks (cut to 10 each)
    assert out["bids"][0][0] == 52.0 and out["bids"][1][0] == 46.0  # best first
    assert out["asks"][0][0] == 55.0 and out["asks"][1][0] == 60.0  # the BUY_NO at 45c is the YES ask at 55c
    assert all(len(r) == 2 and r[1] > 0 for r in out["bids"] + out["asks"])
    assert out["read_at"] == NOW.isoformat().replace("+00:00", "Z") or out["read_at"].startswith("2026-12-05T12:00:00")


def test_book_levels_same_price_levels_add_up() -> None:
    def o(i: str, side: str, price: int, sh: int) -> BookOrder:
        return BookOrder(IntentId(i), "0.0.9", side, Micros(price), Shares(sh), Shares(0), Shares(sh), None)  # type: ignore[arg-type]

    b = Book(WALKING_MARKET, (o("a", "BUY_YES", 500_000, 2_000_000), o("b", "BUY_YES", 500_000, 4_000_000)), NOW)
    out = book_levels(b)
    assert out is not None and out["bids"] == [[50.0, 3.0]] and out["asks"] == []  # 6 shares x 0.50


def test_tick_status_has_books_and_ref_prices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.read = BookRead(ag.read, recorded_book())  # type: ignore[assignment]
    ag.tick(NOW)
    data = next(iter(ag.store.events("status"))).data
    assert data["books"][M]["bids"][0] == [52.0, pytest.approx(23.82, abs=0.01)]
    assert data["books"][M]["asks"][0][0] == 55.0
    refs = data["ref_prices"]
    assert "deribit" in refs
    q = ag.feeds.latest(next(k for k in ag.feeds._slots if k.venue == "deribit"))
    assert q is not None
    assert refs["deribit"]["yes_prob"] == pytest.approx(q.yes_prob)
    assert refs["deribit"]["read_at"].startswith("2026-12-05T12:00:00")


def test_a_book_that_was_not_read_is_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.read = BookRead(ag.read, None)  # type: ignore[assignment]
    ag.tick(NOW)
    assert next(iter(ag.store.events("status"))).data["books"] == {}


def test_bad_slots_and_a_bad_book_do_not_raise_and_decide_the_same(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain = _build(tmp_path / "a")
    plain.startup()
    plain.read = BookRead(plain.read, recorded_book())  # type: ignore[assignment]
    want = [(d.market, d.kind, d.code) for d in plain.tick(NOW)]
    bad = _build(tmp_path / "b")
    bad.startup()
    _bad_slots(bad.feeds)  # no tzinfo / no read time
    broken = recorded_book()
    broken = Book(broken.market, (dataclasses.replace(broken.orders[0], remaining="x"),) + broken.orders[1:], NOW)  # type: ignore[arg-type]
    bad.read = BookRead(bad.read, recorded_book())  # type: ignore[assignment]
    got = [(d.market, d.kind, d.code) for d in bad.tick(NOW)]
    assert got == want
    data = next(iter(bad.store.events("status"))).data
    assert "kalshi" not in data["ref_prices"] and "price_model:SAUCE" not in data["ref_prices"]
    assert book_levels(broken) is None  # a book it cannot read gives nothing, it does not raise


def test_ref_prices_never_raises_on_a_bad_slot() -> None:
    hub = FeedHub([])
    _bad_slots(hub)
    assert hub.ref_prices() == {}


def test_status_json_stays_small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Cap: 8 KB for a full status with a recorded 12/10-level book and every venue. One market costs about 0.6 KB
    (20 levels of ~14 bytes plus a time); the dashboard polls /status every 10 s, and 8 KB keeps it near one TCP window."""
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.read = BookRead(ag.read, recorded_book())  # type: ignore[assignment]
    ag.tick(NOW)
    data = next(iter(ag.store.events("status"))).data
    assert len(json.dumps(data)) < 8192
    assert len(json.dumps(data["books"][M])) < 800
    huge = Book(WALKING_MARKET, tuple(BookOrder(IntentId(f"i{i}"), "0.0.9", "BUY_YES", Micros(10_000 * (1 + i % 90)), Shares(1_000_000), Shares(0), Shares(1_000_000), None) for i in range(500)), NOW)  # type: ignore[arg-type]
    out = book_levels(huge)
    assert out is not None and len(out["bids"]) == BOOK_LEVELS
    assert len(json.dumps(out)) < 800

