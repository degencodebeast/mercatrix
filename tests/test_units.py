"""R129: sizes, fills and positions are Shares (integer micro-shares); Usd is money, compared through usd_micros.
One side-aware conversion at send, floor, integer end to end; one exposure_usd."""

from __future__ import annotations

import typing

from hypothesis import given
from hypothesis import strategies as st

from mercatrix.domain import (
    MICROS_PER_UNIT,
    BookOrder,
    LedgerView,
    MarketId,
    Micros,
    OrderState,
    OwnOrder,
    Portfolio,
    Prob,
    Shares,
    Usd,
    exposure_usd,
    to_micro_shares,
    usd_micros,
)
from mercatrix.ledger import OrderLedger
from mercatrix.venue.prism_orders import PrismOrders, StubPrismOrders

M = MarketId("m-1")


def test_shares_types() -> None:
    assert Shares.__supertype__ is int
    for cls in (BookOrder, OwnOrder):
        hints = typing.get_type_hints(cls)
        assert hints["size"] is Shares and hints["filled"] is Shares
    assert typing.get_type_hints(BookOrder)["remaining"] is Shares
    assert typing.get_args(typing.get_type_hints(Portfolio)["positions"])[1] is Shares
    for fn in (PrismOrders.place, StubPrismOrders.place, OrderLedger.before_send):
        assert typing.get_type_hints(fn)["size"] is Shares, fn


def test_usd_micros() -> None:
    assert usd_micros(Usd(1.0)) == 1_000_000
    assert usd_micros(Usd(0.1 + 0.2)) == usd_micros(Usd(0.3))  # float noise gone at the micro-USD grid
    assert usd_micros(Usd(2.0000004)) == 2_000_000


def test_place_converts_usd_to_micro_shares() -> None:
    """USD 1 BUY NO at yes 0.40 -> floor(1e6 * 1e6 / 600_000); USD 1 BUY YES at yes 0.40 -> 2.5 shares."""
    assert to_micro_shares(Usd(1.0), "BUY_NO", Micros(400_000)) == 1_000_000 * 1_000_000 // 600_000 == 1_666_666
    assert to_micro_shares(Usd(1.0), "BUY_YES", Micros(400_000)) == 2_500_000
    assert to_micro_shares(Usd(1.0), "BUY_YES", Micros(450_000)) == 2_222_222  # floor


def test_exposure_buy_no_uses_one_minus_price() -> None:
    """BUY YES costs shares x yes price; BUY NO (our ask) costs shares x (1 - yes price)."""
    assert exposure_usd(Shares(2_000_000), "BUY_YES", Micros(300_000)) == 0.6
    assert exposure_usd(Shares(2_000_000), "BUY_NO", Micros(300_000)) == 1.4
    o = OwnOrder(intent="i-1", tx=None, market=M, side="BUY_NO", price=Micros(700_000),  # type: ignore[arg-type]
                 size=Shares(3_000_000), filled=Shares(1_000_000), state=OrderState.OPEN, missed_reads=0,
                 created_at=None, ack_at=None, cancel_sent_at=None, gone_at=None,  # type: ignore[arg-type]
                 fair_at_quote=Prob(0.3), reprice_tag=None, cancel_sends=0)
    # the order pays the NO price 0.70 (= 1 - yes 0.30) for the 2 shares still open
    assert LedgerView(orders=(o,), inventory={}, repricing={}).exposure(M) == 1.4


TICKS = st.integers(min_value=1, max_value=99).map(lambda c: Micros(c * 10_000))  # the 1c tick grid


@given(TICKS, st.sampled_from(["BUY_YES", "BUY_NO"]), st.integers(min_value=1_000_000, max_value=50_000_000))
def test_conversion_never_exceeds_usd(yes: Micros, side: str, usd_u: int) -> None:
    """exposure(convert(usd)) <= usd, and the gap is under one micro-share's cost."""
    usd = Usd(usd_u / MICROS_PER_UNIT)
    shares = to_micro_shares(usd, side, yes)  # type: ignore[arg-type]
    paid = yes if side == "BUY_YES" else MICROS_PER_UNIT - yes  # micro-USD per share
    cost_u = shares * paid  # micro-USD x 1e6 (micro-shares x micro-USD per share)
    assert cost_u <= usd_u * MICROS_PER_UNIT
    assert usd_u * MICROS_PER_UNIT - cost_u < paid  # less than one micro-share's cost
    assert usd_micros(exposure_usd(shares, side, yes)) <= usd_u  # type: ignore[arg-type]


def test_conversion_matches_prototype_order() -> None:
    """[I] No recorded order with collateral, price and quantity is in the repo or the allowed notes, so this
    checks the spec's statement of the prototype formula, QTY = COLLATERAL * 1000000 // PRICE, where PRICE is
    the micro-USD paid per share (yes price for BUY YES, 1 - yes price for BUY NO, research note: BUY NO
    collateral = qty x (1 - yes price)). Values: the minimum order (USD 1) against the recorded 52c Seed bid."""
    collateral, yes = 1_000_000, 520_000
    assert to_micro_shares(Usd(1.0), "BUY_NO", Micros(yes)) == collateral * 1000000 // (1_000_000 - yes) == 2_083_333
    assert to_micro_shares(Usd(1.0), "BUY_YES", Micros(yes)) == collateral * 1000000 // yes == 1_923_076


def _gone_with_growth(tmp_path: object, growth: int) -> tuple[list[tuple[str, str]], OrderLedger]:
    from ledger_helpers import at, new_ledger

    from mercatrix.domain import Book, BookOrder, IntentId, PrismKey

    led, _ = new_ledger(tmp_path)  # type: ignore[arg-type]
    i = IntentId("i-1")
    led.before_send(i, M, "BUY_YES", Micros(450_000), Shares(2_222_222), Prob(0.5), at(0))
    shown = BookOrder(i, "0.0.1", "BUY_YES", Micros(450_000), Shares(2_222_222), Shares(0), Shares(2_222_222), None)
    key = PrismKey(M, "YES")
    led.reconcile({M: Book(M, (shown,), at(1))}, Portfolio((), {key: Shares(5)}, True), at(1))
    led.reconcile({M: Book(M, (), at(11))}, Portfolio((), {key: Shares(5)}, True), at(11))  # miss 1
    p = Portfolio((), {key: Shares(5 + growth)}, True)
    return list(led.reconcile({M: Book(M, (), at(21))}, p, at(21))), led


def test_r128_compares_micro_shares(tmp_path: object) -> None:
    """R128 on integer micro-shares: growth equal to the open 2_222_222, or one micro-share short (venue rounding),
    fills it; two short is a partial fill and a HALT."""
    from pathlib import Path

    base = Path(str(tmp_path))
    for n, (growth, filled, halts) in enumerate([(2_222_222, 2_222_222, False), (2_222_221, 2_222_222, False),
                                                 (2_222_220, 2_222_220, True)]):
        d = base / str(n)
        d.mkdir()
        problems, led = _gone_with_growth(d, growth)
        from mercatrix.domain import IntentId

        assert led.order(IntentId("i-1")).filled == filled
        assert bool(problems) is halts
