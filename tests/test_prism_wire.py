"""R111 (GetBook decode against the recorded public reply), R28 (UUIDv7 age), framing and codec round trips."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mercatrix.domain import IntentId, MarketId, Micros, PrismMarket, Shares
from mercatrix.venue import prism_wire as w

FIX = Path(__file__).parent / "fixtures" / "r111"
BTC60K = MarketId("01a21f39-d771-70ef-944d-5abc2cf85d99")
CAPTURED = datetime(2026, 12, 5, 6, 22, tzinfo=UTC)  # README: captured ~06:22 UTC
SEED = "0.0.10942344"


def _recorded_body() -> bytes:
    return base64.b64decode((FIX / "prism_getbook_btc60k.grpcweb.b64").read_text())


def test_prism_wire_decodes_recorded_book() -> None:
    book = w.decode_book(BTC60K, _recorded_body(), CAPTURED)
    assert book.market == BTC60K and book.read_at == CAPTURED
    assert len(book.orders) == 22
    bids = [o for o in book.orders if o.side == "BUY_YES"]
    asks = [o for o in book.orders if o.side == "BUY_NO"]
    assert bids and asks and len(bids) + len(asks) == 22
    best_bid = max(bids, key=lambda o: o.price)
    # The 52c Seed bid (research 01): owner, price, remaining micro-shares.
    assert best_bid.intent == IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")
    assert (best_bid.owner, best_bid.price, best_bid.remaining) == (SEED, Micros(520_000), Shares(45_804_051))
    assert best_bid.filled == 0 and best_bid.size == best_bid.remaining  # the book shows the remainder only
    # An ask is a BUY NO: limit_yes_price is the YES price; our BookOrder price is the NO price paid.
    a = next(o for o in asks if o.intent == IntentId("01a21f96-5d30-718c-9b4c-78b613e11553"))
    assert (a.price, a.remaining) == (Micros(60_000), Shares(166_666_666))
    assert min(1_000_000 - o.price for o in asks) > best_bid.price  # the recorded book does not cross


def test_prism_wire_owner_map_applies_before_compare() -> None:
    book = w.decode_book(BTC60K, _recorded_body(), CAPTURED, owner_of=lambda o: "mapped:" + o)
    assert all(o.owner == "mapped:" + SEED for o in book.orders)


def test_recorded_trailer_status_ok() -> None:
    data, trailers = w.unframe(_recorded_body())
    assert len(data) == 1 and len(data[0]) == 1408 and trailers == {"grpc-status": "0"}


def test_reply_with_error_status_raises() -> None:
    with pytest.raises(w.WireError, match="grpc-status 14"):
        w.reply_payload(w.grpc_body(b"", status=14, message="unavailable"))


def test_cut_frame_raises() -> None:
    with pytest.raises(w.WireError):
        w.unframe(_recorded_body()[:100])


def test_uuid7_real_prism_id() -> None:
    """R28: the recorded Seed bid id decodes to its creation time (48-bit ms = 0x01a21f857676)."""
    t = w.uuid7_time(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), CAPTURED)
    assert t == datetime(2026, 11, 28, 0, 19, 30, 38_000, tzinfo=UTC)
    assert t is not None and timedelta(days=7) < CAPTURED - t < timedelta(days=8)
    # The same id read "before" its own time is in the future -> None.
    assert w.uuid7_time(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), t - timedelta(seconds=1)) is None
    # Not v7 (v4 nibble), wrong variant, wrong shape -> None.
    assert w.uuid7_time(IntentId("01a21f85-7676-4505-957a-962e3c1ac61c"), CAPTURED) is None
    assert w.uuid7_time(IntentId("01a21f85-7676-7505-157a-962e3c1ac61c"), CAPTURED) is None
    assert w.uuid7_time(IntentId("i-old"), CAPTURED) is None
    assert w.uuid7_time(IntentId("01a21f857676-7505-957a-962e3c1ac61c"), CAPTURED) is None


@given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1), timezones=st.just(UTC)))
def test_new_uuid7_round_trips_its_time(now: datetime) -> None:
    i = w.new_uuid7(now)
    t = w.uuid7_time(i, now)
    assert t is not None and timedelta(0) <= now - t < timedelta(milliseconds=1)  # floored to the ms


_orders = st.builds(
    w.WireOrder,
    tx_id=st.text("0123456789abcdef-", min_size=1, max_size=36),
    account_id=st.text("0123456789.", min_size=1, max_size=20),
    limit_yes_price=st.integers(1, 999_999),
    shares_remaining=st.integers(1, 10**15),
    side=st.sampled_from([0, 1]),
    action=st.just(0),
)


@given(st.lists(_orders, max_size=30))
def test_book_encode_decode_round_trip(orders: list[w.WireOrder]) -> None:
    body = w.grpc_body(w.encode_book_snapshot(orders))
    out = w.decode_book_snapshot(w.reply_payload(body))
    bids = [o for o in orders if o.side == 0]
    asks = [o for o in orders if o.side != 0]
    assert out == bids + asks


@given(st.lists(_orders, max_size=10))
def test_book_order_price_is_paid_price(orders: list[w.WireOrder]) -> None:
    for o in orders:
        b = w.book_order_of(o, o.account_id)
        assert w.wire_order_of(b) == o
        assert b.price == (o.limit_yes_price if o.side == 0 else 1_000_000 - o.limit_yes_price)


def test_portfolio_round_trip() -> None:
    intents = [
        w.WireIntent("01a00000-0000-7000-8000-000000000001", "m1", "0.0.7", 0, 0, 400_000, 2_500_000, 1_000_000),
        w.WireIntent("01a00000-0000-7000-8000-000000000002", "m1", "0.0.7", 1, 0, 600_000, 2_500_000, 0),
    ]
    p = w.decode_portfolio(w.grpc_body(w.encode_portfolio({"m1": (1_000_000, 0)}, intents)))
    assert p.read_ok
    assert {(o.intent[-1], o.side, o.price, o.size, o.filled, o.remaining) for o in p.open_intents} == {
        ("1", "BUY_YES", 400_000, 2_500_000, 1_000_000, 1_500_000),
        ("2", "BUY_NO", 400_000, 2_500_000, 0, 2_500_000),
    }
    assert sorted(p.positions.values()) == [0, 1_000_000]


def test_markets_round_trip_and_tick() -> None:
    m = PrismMarket(MarketId("m1"), "BTC above 60k", "rules text", datetime(2026, 12, 16, tzinfo=UTC), Micros(1))
    out = w.decode_markets(w.grpc_body(w.encode_markets([m])), Micros(10_000))
    assert out == [PrismMarket(m.market, m.title, m.rules_text, m.closes_at, Micros(10_000))]


def test_std_response_negative_code() -> None:
    assert w.decode_std(w.encode_std("bad", -3)) == w.StdResponse("bad", -3)
