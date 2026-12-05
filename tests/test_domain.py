"""R1, R2: full series identity and price units."""

from __future__ import annotations

import inspect
import typing

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mercatrix.domain import (
    MICROS_PER_UNIT,
    MarketId,
    Micros,
    PrismKey,
    Prob,
    RefKey,
    SeriesKey,
    micros_to_prob,
    prob_to_micros,
)
from mercatrix.venue.prism_orders import PrismOrders, StubPrismOrders


def test_series_key_full_identity() -> None:
    yes = PrismKey(MarketId("m1"), "YES")
    no = PrismKey(MarketId("m1"), "NO")
    k60 = RefKey("deribit", "BTC-18DEC26", "60000")
    k65 = RefKey("deribit", "BTC-18DEC26", "65000")
    series: dict[SeriesKey, float] = {yes: 0.41, k60: 0.11}
    # same market id, other outcome: not found
    with pytest.raises(KeyError):
        series[no]
    # same venue market, other strike: not found
    with pytest.raises(KeyError):
        series[k65]
    # a bare market id is never a key
    with pytest.raises(KeyError):
        series["m1"]  # type: ignore[index]
    with pytest.raises(KeyError):
        series["BTC-18DEC26"]  # type: ignore[index]
    # a Prism key never equals a reference key with the same text
    assert PrismKey(MarketId("BTC-18DEC26"), "YES") != RefKey("deribit", "BTC-18DEC26", None)
    assert set(typing.get_args(SeriesKey)) == {PrismKey, RefKey}
    # RefVenue is one checked set
    with pytest.raises(ValueError):
        RefKey("binance", "BTC", None)  # type: ignore[arg-type]
    for v in ("polymarket", "kalshi", "deribit", "price_model:HBAR", "price_model:SAUCE"):
        RefKey(v, "x", None)  # type: ignore[arg-type]


def test_price_units() -> None:
    # Prob never reaches place: its price parameter is Micros (an int NewType)
    for cls in (PrismOrders, StubPrismOrders):
        hints = typing.get_type_hints(cls.place, globalns=vars(inspect.getmodule(cls)))
        assert hints["price"] is Micros
        assert hints["size"].__name__ == "Shares"  # R129: integer micro-shares at the venue
    assert Micros.__supertype__ is int
    assert Prob.__supertype__ is float
    # conversions
    assert prob_to_micros(Prob(0.41)) == 410_000
    assert micros_to_prob(Micros(10_000)) == 0.01
    with pytest.raises(TypeError):
        micros_to_prob(0.41)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        prob_to_micros(Prob(1.01))


@given(st.integers(min_value=0, max_value=MICROS_PER_UNIT))
def test_micros_round_trip(m: int) -> None:
    assert prob_to_micros(micros_to_prob(Micros(m))) == m
