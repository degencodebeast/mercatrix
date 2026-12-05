"""Gate 02 round 1 (Sonnet half): one test per guard that had no test (surviving mutants), plus the restart probe."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from ledger_helpers import M2, T0, M, at, bo, new_ledger, no, place, reconcile, sh, state_of, yes

from mercatrix.domain import (
    FillEvent,
    IntentId,
    Micros,
    OrderState,
    Shares,
    SubmitResult,
    TxId,
    Usd,
    paid_micros,
)
from mercatrix.ledger import OrderLedger, fill_id, net_usd
from mercatrix.policy import Policy


def _fill(led: OrderLedger, intent: str, cum: float, shares: float, side: str = "BUY_YES", price: int = 450_000,
          now: datetime = T0) -> bool:
    i = IntentId(intent)
    return led.on_fill(FillEvent(fill_id(i, sh(cum)), i, M, side, sh(shares), Micros(price), Usd(0.0)), now)  # type: ignore[arg-type]


def _cancel(led: OrderLedger, intent: str, s: float) -> None:
    i = IntentId(intent)
    led.before_cancel(i, at(s))
    led.on_cancel_result(i, SubmitResult(i, None, "ACCEPTED"), at(s))


# --- the Sonnet high finding (= F2) -----------------------------------------------------------------------


def test_restart_place_before_first_read_gone_no_false_fill(tmp_path: Path) -> None:
    """After a restart the Store holds fills for an old YES position. The agent places before the first good read;
    the venue drops the order. The old position must not be read as this order's fill."""
    led, store = new_ledger(tmp_path)
    place(led, "old", size=2.0)
    reconcile(led, at(1), {M: (bo("old", size=2.0, filled=2.0),)}, positions={yes(): 2.0})
    again = OrderLedger(Policy(mode="PAPER"), store)
    place(again, "new", size=1.0, now=at(50))
    reconcile(again, at(60), {M: ()}, positions={yes(): 2.0})
    problems = reconcile(again, at(70), {M: ()}, positions={yes(): 2.0})
    assert [c for c, _ in problems] == ["reconcile_mismatch"]
    assert [f.intent for f in again.fills()] == [IntentId("old")]
    assert again.order(IntentId("new")).filled == 0


# --- fills ----------------------------------------------------------------------------------------------


def test_fill_while_pending_cancel_stays_pending_cancel(tmp_path: Path) -> None:
    """R15, R107: a partial fill of an order in PENDING_CANCEL keeps PENDING_CANCEL (never PARTIAL)."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    _cancel(led, "a", 1)
    assert _fill(led, "a", 0.4, 0.4) is True
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.PENDING_CANCEL, sh(0.4))
    reconcile(led, at(5), {M: (bo("a", filled=0.6),)})  # the same through the book
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.PENDING_CANCEL, sh(0.6))


def test_fill_on_finished_order_does_not_resurrect(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(0))
    _cancel(led, "a", 1)
    reconcile(led, at(10), {M: ()}, positions={})
    reconcile(led, at(20), {M: ()}, positions={})
    assert state_of(led, "a") == OrderState.CANCELED
    _fill(led, "a", 0.3, 0.3, now=at(21))  # a late report of a fill
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.CANCELED, 0)


def test_overfill_clamps_to_size(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    _fill(led, "a", 1.5, 1.5)
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.FILLED, sh(1.0))


# --- cancels --------------------------------------------------------------------------------------------


def test_cancel_of_finished_order_refused(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "a", ack="REJECTED")
    with pytest.raises(ValueError, match="finished"):
        led.before_cancel(IntentId("a"), at(1))
    assert state_of(led, "a") == OrderState.FAILED


def test_second_cancel_keeps_send_time_and_count(tmp_path: Path) -> None:
    """R106: a repeated cancel-all must not reset cancel_sent_at or cancel_sends (that would hide
    cancel_not_working)."""
    led, store = new_ledger(tmp_path)
    place(led, "a")
    _cancel(led, "a", 0)
    led.on_resend(IntentId("a"), at(60))
    led.before_cancel(IntentId("a"), at(70))  # cancel-all again
    o = led.order(IntentId("a"))
    assert (o.cancel_sent_at, o.cancel_sends) == (at(60), 1)
    assert len(list(store.events("order_cancel_pending"))) == 1


def test_before_cancel_resets_missed_reads(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", now=at(0))
    reconcile(led, at(10), {M: ()}, positions={})
    assert led.order(IntentId("a")).missed_reads == 1
    led.before_cancel(IntentId("a"), at(11))
    assert led.order(IntentId("a")).missed_reads == 0


# --- reads ----------------------------------------------------------------------------------------------


def test_open_intent_only_in_portfolio_is_shown(tmp_path: Path) -> None:
    """An order in the open intents but not in the book is live (not a miss); its fills come from shares_filled."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=2.0)
    for s in (10, 20, 30):
        assert reconcile(led, at(s), {M: ()}, open_intents=(bo("a", size=2.0, filled=0.5),),
                         positions={yes(): 0.5}) == []
    o = led.order(IntentId("a"))
    assert (o.state, o.filled, o.missed_reads) == (OrderState.PARTIAL, sh(0.5), 0)


def test_identity_conflict_by_size_only(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    problems = reconcile(led, at(1), {M: (bo("a", size=1.5),)})
    assert [c for c, _ in problems] == ["reconcile_mismatch"] and "a" in problems[0][1]


def test_older_book_does_not_move_state_back(tmp_path: Path) -> None:
    """R18 freshness: a book read older than the last one applied for the market changes nothing."""
    led, _ = new_ledger(tmp_path)
    place(led, "a", size=1.0)
    reconcile(led, at(20), {M: (bo("a", filled=0.4),)})
    before = led.order(IntentId("a"))
    reconcile(led, at(10), {M: ()})  # an out-of-order older read: no miss
    assert led.order(IntentId("a")) == before


@pytest.mark.parametrize(("s", "misses"), [(4.999, 0), (5.0, 1)])
def test_pending_lookup_boundary(tmp_path: Path, s: float, misses: int) -> None:
    """R18: a missing pending order is looked up from pending_lookup_after_s (5 s) on, including exactly 5 s."""
    led, _ = new_ledger(tmp_path)
    place(led, "u", ack="UNKNOWN", now=T0)
    reconcile(led, at(s), {M: ()})
    assert led.order(IntentId("u")).missed_reads == misses


@pytest.mark.parametrize(("filled", "state"), [(0.0, OrderState.OPEN), (0.25, OrderState.PARTIAL)])
def test_pending_create_seen_takes_open_or_partial(tmp_path: Path, filled: float, state: OrderState) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "a", ack=None)
    reconcile(led, at(1), {M: (bo("a", filled=filled),)})
    assert state_of(led, "a") == state


# --- acks -----------------------------------------------------------------------------------------------


def test_late_acks(tmp_path: Path) -> None:
    """A late REJECTED never turns OPEN into FAILED; a late UNKNOWN never moves OPEN back to UNKNOWN_SUBMIT; a
    late ACCEPTED moves UNKNOWN_SUBMIT to OPEN; the ack carries the Hedera tx id."""
    led, store = new_ledger(tmp_path)
    for i in ("r", "u"):
        place(led, i, ack=None)
    reconcile(led, at(1), {M: (bo("r"), bo("u"))})  # the book shows both: OPEN before any ack
    led.on_submit(IntentId("r"), SubmitResult(IntentId("r"), None, "REJECTED"), at(2))
    led.on_submit(IntentId("u"), SubmitResult(IntentId("u"), None, "UNKNOWN"), at(2))
    assert (state_of(led, "r"), state_of(led, "u")) == (OrderState.OPEN, OrderState.OPEN)
    place(led, "late", ack="UNKNOWN", market=M2)
    tx = TxId("0.0.5005@1733400000.000000001")
    led.on_submit(IntentId("late"), SubmitResult(IntentId("late"), tx, "ACCEPTED"), at(3))
    o = led.order(IntentId("late"))
    assert (o.state, o.tx, o.ack_at) == (OrderState.OPEN, tx, at(3))
    assert [e.data["tx"] for e in store.events("order_ack")][-1] == tx


# --- reprice tags ---------------------------------------------------------------------------------------


def _ready(led: OrderLedger, tags: tuple[str, str]) -> None:
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "i-bid", now=at(0))
    place(led, "i-ask", side="BUY_NO", price=500_000, now=at(0))
    led.before_cancel(IntentId("i-bid"), at(1), IntentId(tags[0]))
    led.before_cancel(IntentId("i-ask"), at(1), IntentId(tags[1]))
    reconcile(led, at(10), {M: ()}, positions={})
    reconcile(led, at(20), {M: ()}, positions={})


def test_reprice_finished_other_rid_keeps_tags(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    _ready(led, ("i-ask", "i-ask"))
    led.reprice_finished(M, IntentId("i-other"), "placed", at(21))
    assert led.view().repricing == {M: ("ready", IntentId("i-ask"))}


def test_reprice_tag_is_the_lowest(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    _ready(led, ("i-z", "i-a"))
    assert led.view().repricing[M][1] == IntentId("i-a")


# --- units ----------------------------------------------------------------------------------------------


def test_entry_value_rounds_to_the_micro() -> None:
    """net_usd rounds the entry to whole Micros (round, not int): 0.4499999999 -> 450_000."""
    assert net_usd(1_000_000, 0.4499999999) == 0.45
    assert net_usd(-1_000_000, 0.4499999999) == -0.55


@pytest.mark.parametrize(("yes", "ok"), [(0, False), (1_000_000, False), (1, True), (999_999, True)])
def test_paid_micros_bounds(yes: int, ok: bool) -> None:
    if ok:
        assert paid_micros("BUY_YES", Micros(yes)) == yes
        assert paid_micros("BUY_NO", Micros(yes)) == 1_000_000 - yes
    else:
        with pytest.raises(ValueError):
            paid_micros("BUY_YES", Micros(yes))
        with pytest.raises(ValueError):
            paid_micros("BUY_NO", Micros(yes))


def test_shares_helper() -> None:
    assert sh(0.4) == Shares(400_000) and no(M2).outcome == "NO"
