"""Gate 02 fix round 1 (R128 F1-F3, R129): the reviewer's attack cases plus the named spec tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from ledger_helpers import M, at, bo, new_ledger, place, reconcile, sh, state_of, yes

from mercatrix.domain import IntentId, Micros, OrderState, SubmitResult, Usd, to_micro_shares
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy


def _cancel(led: OrderLedger, intent: str, s: float) -> None:
    i = IntentId(intent)
    led.before_cancel(i, at(s))
    led.on_cancel_result(i, SubmitResult(i, None, "ACCEPTED"), at(s))


# --- F1: the order's filled amount is the max of the book and the portfolio's shares_filled ----------------


def test_stale_book_vs_shares_filled_takes_max(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "b", size=2.0)
    reconcile(led, at(1), {M: (bo("b", size=2.0),)}, open_intents=(bo("b", size=2.0, filled=1.0),),
              positions={yes(): 1.0})
    assert led.order(IntentId("b")).filled == sh(1.0)  # the lagging book (0) does not win
    reconcile(led, at(11), {M: (bo("b", size=2.0, filled=0.5),)}, open_intents=(bo("b", size=2.0, filled=0.75),),
              positions={yes(): 1.0})
    assert led.order(IntentId("b")).filled == sh(1.0)  # both lower than counted: never decreases
    assert len(list(store.events("fill"))) == 1


def test_a1_book_lag_over_shares_filled_double_counts(tmp_path: Path) -> None:
    """Order B fills 1 share; the book still shows B filled 0, the portfolio lists B with shares_filled 1 and the
    YES position grew 1. Order A (same key) is gone. Venue truth: YES position = 1 share."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    place(led, "b", size=2.0)
    assert reconcile(led, at(1), {M: (bo("a"), bo("b", size=2.0))}, positions={yes(): 0}) == []
    lagged_b = bo("b", size=2.0, filled=0.0)
    port_b = bo("b", size=2.0, filled=1.0)
    p2 = reconcile(led, at(11), {M: (lagged_b,)}, open_intents=(port_b,), positions={yes(): 1.0})
    p3 = reconcile(led, at(21), {M: (lagged_b,)}, open_intents=(port_b,), positions={yes(): 1.0})
    p4 = reconcile(led, at(31), {M: (bo("b", size=2.0, filled=1.0),)}, open_intents=(port_b,),
                   positions={yes(): 1.0})
    assert led.position(M) == sh(1.0), f"ledger holds {led.position(M)} micro-shares, venue holds {sh(1.0)}"
    assert [c for c, _ in p2 + p3 + p4] == ["reconcile_mismatch"]  # A left with no growth of its own
    assert state_of(led, "a") == OrderState.CANCELED


def test_a1b_shares_filled_used_when_book_shows_order(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "b", size=2.0)
    reconcile(led, at(1), {M: (bo("b", size=2.0),)}, open_intents=(bo("b", size=2.0, filled=1.0),),
              positions={yes(): 1.0})
    assert led.order(IntentId("b")).filled == sh(1.0)


# --- F2: no baseline before the first good portfolio read of a run ----------------------------------------


def test_unknown_baseline_halts(tmp_path: Path) -> None:
    """Restart with an old YES position (fills in the Store); the first read of the run comes after the place
    and never shows the order; the position never grew. Unknown baseline -> HALT, no inferred fill."""
    led, store = new_ledger(tmp_path)
    place(led, "old", size=1.0)
    reconcile(led, at(1), {M: (bo("old", filled=1.0),)}, positions={yes(): 1.0})
    assert state_of(led, "old") == OrderState.FILLED
    led2 = OrderLedger(Policy(mode="PAPER"), store)  # restart: fills fold from the Store
    assert led2.position(M) == sh(1.0)
    place(led2, "new", size=1.0, now=at(100))  # no good read yet in this run
    p1 = reconcile(led2, at(110), {M: ()}, positions={yes(): 1.0})
    p2 = reconcile(led2, at(120), {M: ()}, positions={yes(): 1.0})
    assert [c for c, _ in p1 + p2] == ["reconcile_mismatch"]
    assert "baseline" in (p1 + p2)[0][1]
    assert led2.position(M) == sh(1.0)
    assert state_of(led2, "new") == OrderState.CANCELED


# --- F3: the growth check for a gone PENDING_CANCEL order ---------------------------------------------------


def test_fill_during_pending_cancel_inferred(tmp_path: Path) -> None:
    """Cancel sent; the venue fills the order in full before the cancel lands; the book never showed the fill;
    YES grew 1 share -> inferred fill at the limit price, FILLED, no HALT."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0, price=430_000)
    reconcile(led, at(1), {M: (bo("a", price=430_000),)}, positions={yes(): 0})
    _cancel(led, "a", 2)
    p1 = reconcile(led, at(11), {M: ()}, positions={yes(): 1.0})
    p2 = reconcile(led, at(21), {M: ()}, positions={yes(): 1.0})
    assert p1 + p2 == []
    assert led.position(M) == sh(1.0)
    assert state_of(led, "a") == OrderState.FILLED
    assert [f.price for f in led.fills()] == [430_000]


def test_pending_cancel_gone_no_growth_canceled(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    reconcile(led, at(1), {M: (bo("a"),)}, positions={yes(): 0.25})
    _cancel(led, "a", 2)
    p = reconcile(led, at(11), {M: ()}, positions={yes(): 0.25}) + reconcile(led, at(21), {M: ()},
                                                                            positions={yes(): 0.25})
    assert p == []
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.CANCELED, 0)
    assert led.position(M) == 0


def test_pending_cancel_partial_then_cancel_no_halt(tmp_path: Path) -> None:
    """The normal partial-fill-then-cancel case: 0.4 of 1 share fills before the cancel lands, unseen."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0, price=440_000)
    reconcile(led, at(1), {M: (bo("a", price=440_000),)}, positions={})
    _cancel(led, "a", 2)
    p = reconcile(led, at(11), {M: ()}, positions={yes(): 0.4}) + reconcile(led, at(21), {M: ()},
                                                                           positions={yes(): 0.4})
    assert p == []
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.CANCELED, sh(0.4))
    assert [(f.shares, f.price) for f in led.fills()] == [(sh(0.4), 440_000)]


@pytest.mark.parametrize("pending_cancel", [False, True])
def test_growth_over_remainder_halts(tmp_path: Path, pending_cancel: bool) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    reconcile(led, at(1), {M: (bo("a"),)}, positions={})
    if pending_cancel:
        _cancel(led, "a", 2)
    p = reconcile(led, at(11), {M: ()}, positions={yes(): 1.5}) + reconcile(led, at(21), {M: ()},
                                                                           positions={yes(): 1.5})
    assert [c for c, _ in p] == ["reconcile_mismatch"] and "over" in p[0][1]
    assert led.position(M) == sh(1.0)  # only the order's own size is ever inferred


def test_fill_after_cancel_book_shows_partial_then_gone(tmp_path: Path) -> None:
    """Book shows the fill while PENDING_CANCEL: counted once, then gone -> CANCELED, no second count."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    reconcile(led, at(1), {M: (bo("a"),)}, positions={})
    led.before_cancel(IntentId("a"), at(2))
    reconcile(led, at(11), {M: (bo("a", filled=0.4),)}, positions={yes(): 0.4})
    reconcile(led, at(12), {M: (bo("a", filled=0.4),)}, positions={yes(): 0.4})
    assert reconcile(led, at(21), {M: ()}, positions={yes(): 0.4}) == []
    assert reconcile(led, at(31), {M: ()}, positions={yes(): 0.4}) == []
    assert state_of(led, "a") == OrderState.CANCELED and led.position(M) == sh(0.4)


# --- R129: refused conversions -------------------------------------------------------------------------------


@pytest.mark.parametrize("side", ["BUY_YES", "BUY_NO"])
@pytest.mark.parametrize(("usd", "yes_price"), [(1.0, 0), (1.0, 1_000_000), (1.0, -5), (1.0, 1_000_001),
                                                (0.0, 500_000), (-1.0, 500_000), (0.0000004, 500_000)])
def test_to_micro_shares_refuses_bad_input(side: str, usd: float, yes_price: int) -> None:
    with pytest.raises(ValueError):
        to_micro_shares(Usd(usd), side, Micros(yes_price))  # type: ignore[arg-type]


@pytest.mark.parametrize("side", ["BUY_YES", "BUY_NO"])
@pytest.mark.parametrize("yes_price", [1, 2, 3, 7, 333_333, 500_000, 999_998, 999_999])
@pytest.mark.parametrize("usd", [0.000001, 0.01, 0.1, 0.3, 1.0, 1.23456789, 3.999999, 4.0])
def test_units_floor_edges(side: str, yes_price: int, usd: float) -> None:
    s = to_micro_shares(Usd(usd), side, Micros(yes_price))  # type: ignore[arg-type]
    um = round(usd * 1_000_000)
    paid = yes_price if side == "BUY_YES" else 1_000_000 - yes_price
    assert s * paid <= um * 1_000_000 and um * 1_000_000 - s * paid < paid


def test_r23_check_restarts_after_cancel_rejected(tmp_path: Path) -> None:
    """A rejected cancel ends that cancel: an order placed after it is not 'placed during the cancel' when the
    order is cancelled again later and then leaves (deep-profile find)."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    led.before_cancel(IntentId("a"), at(2))
    led.on_cancel_result(IntentId("a"), SubmitResult(IntentId("a"), None, "REJECTED"), at(2))
    place(led, "b", size=1.0, price=300_000, side="BUY_NO", now=at(3))  # allowed: no cancel pending
    _cancel(led, "a", 4)
    shown_b = (bo("b", side="BUY_NO", price=300_000),)
    p = reconcile(led, at(11), {M: shown_b}, positions={}) + reconcile(led, at(21), {M: shown_b}, positions={})
    assert p == []
    assert state_of(led, "a") == OrderState.CANCELED


def test_growth_not_given_while_another_order_on_the_key_is_missing(tmp_path: Path) -> None:
    """A's cancel lands with no fill; B (same key) fills in full and leaves one read later. When A goes, B is
    missing and its fill is not seen yet: A must not take that growth (HALT, no fill); B then takes it."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    place(led, "b", size=1.0, price=440_000, now=at(1))
    _cancel(led, "a", 2)
    b = bo("b", price=440_000)
    assert reconcile(led, at(11), {M: (b,)}, positions={}) == []  # A missed 1, B shown
    p = reconcile(led, at(21), {M: ()}, positions={yes(): 1.0})  # A gone, B missed 1, B's fill not seen
    assert [c for c, _ in p] == ["reconcile_mismatch"] and "a" in p[0][1]
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.CANCELED, 0)
    assert reconcile(led, at(31), {M: ()}, positions={yes(): 1.0}) == []  # B gone: takes its own growth
    assert state_of(led, "b") == OrderState.FILLED
    assert led.position(M) == sh(1.0)


def test_pending_cancel_gone_no_growth_with_missing_peer_no_halt(tmp_path: Path) -> None:
    """Nothing to split: with no growth a gone PENDING_CANCEL order is CANCELED even if a peer is missing."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    place(led, "b", size=1.0, price=440_000, now=at(1))
    _cancel(led, "a", 2)
    reconcile(led, at(11), {M: (bo("b", price=440_000),)}, positions={})
    assert reconcile(led, at(21), {M: ()}, positions={}) == []
    assert state_of(led, "a") == OrderState.CANCELED
