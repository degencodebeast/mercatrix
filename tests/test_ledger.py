"""Ticket 2: OrderLedger order states, reconcile, fills, entry price, derived repricing, cancel resends.
Trace rows R14-R24, R106 (spec 5.2, 5.8). The tests drive the ledger with plain values and a temp Store."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

import pytest
from ledger_helpers import M2, T0, M, at, bo, new_ledger, no, place, reconcile, sh, state_of, yes

from mercatrix import ledger as ledger_mod
from mercatrix.domain import (
    FillEvent,
    IntentId,
    Micros,
    OrderState,
    Prob,
    SubmitResult,
    Usd,
)
from mercatrix.ledger import PlaceRefused, fill_id
from mercatrix.policy import Policy
from mercatrix.store import EventKind, SqliteStore, StoreEvent


def _ev(store: SqliteStore, kind: EventKind) -> list[dict[str, object]]:
    return [e.data for e in store.events(kind)]


def _cancel_ok(led: ledger_mod.OrderLedger, intent: str, now: object, tag: str | None = None) -> None:
    i = IntentId(intent)
    led.before_cancel(i, now, IntentId(tag) if tag else None)  # type: ignore[arg-type]
    led.on_cancel_result(i, SubmitResult(i, None, "ACCEPTED"), now)  # type: ignore[arg-type]


# --- R14 --------------------------------------------------------------------------------------


def test_exposure_counts_pending(tmp_path: Path) -> None:
    """All PENDING_* and UNKNOWN_SUBMIT count as exposure; finished orders do not. Share counts are powers of
    two at 45c, so the total (shares x 0.45) shows exactly which orders were counted."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-create", size=1.0, ack=None)  # PENDING_CREATE
    place(led, "i-unknown", size=2.0, ack="UNKNOWN")  # UNKNOWN_SUBMIT
    place(led, "i-open", size=4.0)  # OPEN
    place(led, "i-cancel", size=8.0)
    place(led, "i-failed", size=32.0, ack="REJECTED")  # FAILED
    _cancel_ok(led, "i-cancel", T0)  # PENDING_CANCEL
    place(led, "i-other", market=M2, size=64.0)  # other market, OPEN
    assert [state_of(led, i) for i in ("i-create", "i-unknown", "i-open", "i-cancel", "i-failed")] == [
        OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT, OrderState.OPEN, OrderState.PENDING_CANCEL,
        OrderState.FAILED,
    ]
    v = led.view()
    assert v.exposure(M) == pytest.approx(15 * 0.45)
    assert v.exposure(M2) == pytest.approx(64 * 0.45)
    assert v.exposure() == pytest.approx(79 * 0.45)
    assert v.cancel_pending(M) is True
    assert v.cancel_pending(M2) is False


def test_exposure_partial_counts_inventory_and_rest(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-p", size=8.0)
    reconcile(led, at(10), {M: (bo("i-p", size=8.0, filled=3.0),)})
    v = led.view()
    assert state_of(led, "i-p") == OrderState.PARTIAL
    assert (v.inventory[M], v.exposure(M)) == (pytest.approx(3 * 0.45), pytest.approx(8 * 0.45))  # 3 held + 5 resting


# --- R15 --------------------------------------------------------------------------------------


def test_ledger_fill_regression_rejected(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=1.0)
    reconcile(led, at(10), {M: (bo("i-1", filled=0.4),)})
    reconcile(led, at(20), {M: (bo("i-1", filled=0.2),)})  # stale lower filled size: rejected
    o = led.order(IntentId("i-1"))
    assert (o.filled, o.state) == (400_000, OrderState.PARTIAL)
    assert led.view().inventory[M] == pytest.approx(0.4 * 0.45)
    assert len(_ev(store, "fill")) == 1


def test_ledger_dead_order_not_resurrected(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    _cancel_ok(led, "i-1", at(1))
    reconcile(led, at(10), {M: ()})
    reconcile(led, at(20), {M: ()})
    assert state_of(led, "i-1") == OrderState.CANCELED
    problems = reconcile(led, at(30), {M: (bo("i-1"),)})  # a finished order shows up again
    assert state_of(led, "i-1") == OrderState.CANCELED  # never comes back
    assert any("i-1" in str(p) for p in problems)  # the reappearance is a mismatch (-> HALT)
    with pytest.raises(PlaceRefused):
        place(led, "i-1")  # an intent id is never sent twice


def test_cancel_rejected_returns_open(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-open")
    place(led, "i-part", size=2.0)
    reconcile(led, at(5), {M: (bo("i-open"), bo("i-part", size=2.0, filled=0.5))})
    for i in ("i-open", "i-part"):
        led.before_cancel(IntentId(i), at(6))
        led.on_cancel_result(IntentId(i), SubmitResult(IntentId(i), None, "REJECTED"), at(7))
    a, b = led.order(IntentId("i-open")), led.order(IntentId("i-part"))
    assert (a.state, a.cancel_sent_at, a.cancel_sends) == (OrderState.OPEN, None, 0)
    assert (b.state, b.filled) == (OrderState.PARTIAL, 500_000)
    assert [d["status"] for d in _ev(store, "order_cancel_result")] == ["REJECTED", "REJECTED"]
    # only an explicit API rejection reopens: an accepted or unknown cancel result keeps PENDING_CANCEL
    place(led, "i-x", market=M2)
    led.before_cancel(IntentId("i-x"), at(8))
    led.on_cancel_result(IntentId("i-x"), SubmitResult(None, None, "UNKNOWN"), at(9))
    assert state_of(led, "i-x") == OrderState.PENDING_CANCEL


def test_cancel_pending_kept_while_in_book(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    _cancel_ok(led, "i-1", at(1))
    reconcile(led, at(10), {M: (bo("i-1"),)})
    assert state_of(led, "i-1") == OrderState.PENDING_CANCEL
    reconcile(led, at(20), {M: ()})  # one miss
    assert led.order(IntentId("i-1")).missed_reads == 1
    reconcile(led, at(30), {M: (bo("i-1"),)})  # shown again: still PENDING_CANCEL, miss count restarts
    o = led.order(IntentId("i-1"))
    assert (o.state, o.missed_reads) == (OrderState.PENDING_CANCEL, 0)
    reconcile(led, at(40), {M: ()})
    assert state_of(led, "i-1") == OrderState.PENDING_CANCEL  # 1 miss after the reset is not 2


# --- R16 --------------------------------------------------------------------------------------


def test_identity_conflict_halts(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", price=450_000)
    place(led, "i-2", market=M2, price=300_000)
    problems = reconcile(led, at(10), {M: (bo("i-1", price=460_000),), M2: (bo("i-2", price=300_000),)})
    assert any("i-1" in str(p) for p in problems)  # one id, two different orders -> mismatch (HALT)
    assert not any("i-2" in str(p) for p in problems)
    # our id in another market's book is a conflict too
    place(led, "i-3", market=M2, price=200_000)
    problems = reconcile(led, at(20), {M: (bo("i-3", price=200_000),), M2: (bo("i-2", price=300_000),)})
    assert any("i-3" in str(p) for p in problems)


# --- R17 --------------------------------------------------------------------------------------


def test_record_before_send(tmp_path: Path) -> None:
    """The CREATE_PENDING / CANCEL_PENDING events exist before the venue sees the call; ack and cancel
    latency are set from the local send time."""
    led, store = new_ledger(tmp_path)
    seen: list[str] = []

    def venue_place(intent: IntentId) -> SubmitResult:  # stands in for FakePrism (ticket 3)
        rows = _ev(store, "order_create_pending")
        assert [r["intent"] for r in rows] == [intent]
        seen.append("place")
        return SubmitResult(intent, None, "ACCEPTED")

    i = IntentId("i-1")
    led.before_send(i, M, "BUY_NO", Micros(330_000), sh(1.5), Prob(0.6), T0, None)
    led.on_submit(i, venue_place(i), at(0.25))
    row = _ev(store, "order_create_pending")[0]
    assert (row["market"], row["side"], row["price"], row["size"], row["rid"]) == (M, "BUY_NO", 330_000, 1_500_000, None)
    o = led.order(i)
    assert (o.state, o.created_at, o.ack_at) == (OrderState.OPEN, T0, at(0.25))
    assert _ev(store, "order_ack") == [{"intent": i, "status": "ACCEPTED", "tx": None, "latency_ms": 250}]

    def venue_cancel(intent: IntentId) -> SubmitResult:
        assert [r["intent"] for r in _ev(store, "order_cancel_pending")] == [intent]
        seen.append("cancel")
        return SubmitResult(intent, None, "ACCEPTED")

    led.before_cancel(i, at(3))
    led.on_cancel_result(i, venue_cancel(i), at(3.5))
    assert led.order(i).cancel_sent_at == at(3)
    assert _ev(store, "order_cancel_result") == [{"intent": i, "status": "ACCEPTED", "latency_ms": 500}]
    assert seen == ["place", "cancel"]


# --- R18 --------------------------------------------------------------------------------------


def test_pending_never_stuck(tmp_path: Path) -> None:
    """A pending order whose ack is lost becomes OPEN once the book shows it. A missing pending order is
    looked up only after pending_lookup_after_s; it is never set FAILED by a read."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-seen", ack=None)
    place(led, "i-missing", ack=None)
    reconcile(led, at(2), {M: (bo("i-seen"),)})
    assert state_of(led, "i-seen") == OrderState.OPEN
    assert led.order(IntentId("i-missing")).missed_reads == 0  # 2 s < 5 s: not looked up yet
    reconcile(led, at(6), {M: (bo("i-seen"),)})
    o = led.order(IntentId("i-missing"))
    assert (o.state, o.missed_reads) == (OrderState.PENDING_CREATE, 1)
    reconcile(led, at(16), {M: (bo("i-seen"), bo("i-missing"))})
    assert state_of(led, "i-missing") == OrderState.OPEN


def test_ledger_merge_idempotent(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=2.0)
    place(led, "i-2")
    _cancel_ok(led, "i-2", at(1))
    snap = {M: (bo("i-1", size=2.0, filled=0.7),)}
    reconcile(led, at(10), snap)
    first = (led.view(), list(led.fills()), led.reconciled_through)
    reconcile(led, at(10), snap)  # the same book twice: no change
    assert (led.view(), list(led.fills()), led.reconciled_through) == first
    assert led.order(IntentId("i-2")).missed_reads == 1
    assert len(_ev(store, "fill")) == 1


# --- R19 --------------------------------------------------------------------------------------


def test_partial_fill_counts(tmp_path: Path) -> None:
    """USD 1 quote fills 0.4 -> limits use 0.4 held plus 0.6 resting. USD 1 at 50c = 2 shares; 0.8 filled."""
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=2.0, price=500_000)
    reconcile(led, at(10), {M: (bo("i-1", size=2.0, price=500_000, filled=0.8),)})
    v = led.view()
    assert v.inventory[M] == 0.4
    assert v.exposure(M) == 1.0
    o = led.order(IntentId("i-1"))
    assert (o.state, o.filled) == (OrderState.PARTIAL, 800_000)
    f = _ev(store, "fill")[0]
    assert (f["fill_id"], f["shares"], f["price"], f["side"]) == (fill_id(IntentId("i-1"), sh(0.8)), 800_000,
                                                                   500_000, "BUY_YES")


def test_fill_dedupe_across_sources(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    i = place(led, "i-1", side="BUY_NO", price=300_000, size=1.0)
    f = FillEvent(fill_id(i, sh(0.4)), i, M, "BUY_NO", sh(0.4), Micros(300_000), Usd(0.0))
    assert led.on_fill(f, at(5)) is True
    assert led.on_fill(f, at(6)) is False  # same id again (portfolio after executor)
    reconcile(led, at(10), {M: (bo("i-1", side="BUY_NO", price=300_000, filled=0.4),)})  # book diff, same fill
    assert len(led.fills()) == 1
    assert len(_ev(store, "fill")) == 1
    assert led.view().inventory[M] == pytest.approx(-0.4 * 0.30)  # BUY_NO = short YES; cost 0.4 x NO 30c


def test_watermark_not_advanced_on_failure(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    assert led.reconciled_through is None
    reconcile(led, at(10), {M: ()})
    assert led.reconciled_through == at(10)
    led.on_read_failed()
    assert led.reconciled_through == at(10)
    reconcile(led, at(30), {M: ()})
    assert led.reconciled_through == at(30)


class FillWriteFails(SqliteStore):
    def append(self, e: StoreEvent) -> None:
        if e.kind == "fill":
            raise OSError("disk full")
        super().append(e)

    def append_many(self, es: Sequence[StoreEvent]) -> None:
        if any(e.kind == "fill" for e in es):
            raise OSError("disk full")
        super().append_many(es)


def test_fill_stored_first(tmp_path: Path) -> None:
    """The fill is written before memory changes: a failed write leaves inventory, filled size, fills and the
    complete-through mark as they were."""
    store = FillWriteFails(str(tmp_path / "s.sqlite"))
    led = ledger_mod.OrderLedger(Policy(mode="PAPER"), store)
    place(led, "i-1")
    reconcile(led, at(5), {M: (bo("i-1"),)})
    with pytest.raises(OSError):
        reconcile(led, at(10), {M: (bo("i-1", filled=0.4),)})
    o = led.order(IntentId("i-1"))
    assert (o.filled, o.state) == (0.0, OrderState.OPEN)
    assert led.view().inventory.get(M, 0.0) == 0.0
    assert list(led.fills()) == []
    assert led.reconciled_through == at(5)


def test_fills_survive_restart(tmp_path: Path) -> None:
    """Fills are in the Store (state owners table): a new ledger rebuilds fills, inventory and entry from it."""
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=2.0, price=400_000)
    reconcile(led, at(10), {M: (bo("i-1", size=2.0, price=400_000, filled=1.5),)})
    again = ledger_mod.OrderLedger(Policy(mode="PAPER"), store)
    assert [f.fill_id for f in again.fills()] == [f.fill_id for f in led.fills()]
    assert again.view().inventory == {M: pytest.approx(1.5 * 0.40)}
    assert again.entry_price(M) == pytest.approx(0.4)
    rebuilt = again.view().orders  # R128: an order still open in the Store is rebuilt (cancel-all then sees it)
    assert [(o.intent, o.state, o.filled) for o in rebuilt] == [(IntentId("i-1"), OrderState.PARTIAL, sh(1.5))]


# --- R20 --------------------------------------------------------------------------------------


def test_cancel_all_is_each_id(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-a")
    place(led, "i-b", market=M2, ack="UNKNOWN")
    place(led, "i-c")
    place(led, "i-dead", ack="REJECTED")
    _cancel_ok(led, "i-c", at(1))
    assert led.cancel_all_ids() == [IntentId("i-a"), IntentId("i-b"), IntentId("i-c")]  # explicit ids, no wildcard
    assert led.cancel_all_ids(M2) == [IntentId("i-b")]


# --- R21 --------------------------------------------------------------------------------------


def _fill(led: ledger_mod.OrderLedger, n: int, side: str, size: float, price: int) -> None:
    i = IntentId(f"f-{n}")
    led.on_fill(FillEvent(fill_id(i, sh(size)), i, M, side, sh(size), Micros(price), Usd(0.0)), at(n))  # type: ignore[arg-type]


def test_entry_price_rules(tmp_path: Path) -> None:
    """Add on the same side -> weighted average; reduce -> keep entry; flip -> fill price (YES-equivalent)."""
    led, _ = new_ledger(tmp_path)
    assert led.entry_price(M) is None
    _fill(led, 1, "BUY_YES", 1.0, 400_000)
    assert led.entry_price(M) == pytest.approx(0.40)
    _fill(led, 2, "BUY_YES", 3.0, 600_000)  # add: (1 x 0.40 + 3 x 0.60) / 4
    assert led.entry_price(M) == pytest.approx(0.55)
    _fill(led, 3, "BUY_NO", 1.0, 300_000)  # reduce (sell YES at 0.70): entry kept
    assert (led.view().inventory[M], led.entry_price(M)) == (pytest.approx(3 * 0.55), pytest.approx(0.55))
    _fill(led, 4, "BUY_NO", 5.0, 200_000)  # flip to short 2 at YES 0.80: entry = fill price
    assert (led.view().inventory[M], led.entry_price(M)) == (pytest.approx(-2 * 0.20), pytest.approx(0.80))
    _fill(led, 5, "BUY_YES", 2.0, 700_000)  # exactly flat: no entry
    assert (led.view().inventory.get(M, 0.0), led.entry_price(M)) == (0.0, None)


# --- R22 --------------------------------------------------------------------------------------


def test_failed_read_is_not_a_miss(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    place(led, "i-2", market=M2)
    _cancel_ok(led, "i-1", at(1))
    _cancel_ok(led, "i-2", at(1))
    for _ in range(5):
        led.on_read_failed()  # portfolio read failed: no reconcile, no miss
    reconcile(led, at(10), {M2: ()})  # the M book read failed: M is absent, not empty
    reconcile(led, at(20), {M2: ()})
    a, b = led.order(IntentId("i-1")), led.order(IntentId("i-2"))
    assert (a.state, a.missed_reads) == (OrderState.PENDING_CANCEL, 0)
    assert b.state == OrderState.CANCELED


# --- R23 --------------------------------------------------------------------------------------


def test_cancel_ack_not_final(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    _cancel_ok(led, "i-1", at(1))
    assert state_of(led, "i-1") == OrderState.PENDING_CANCEL
    assert led.view().exposure(M) == 0.45  # still exposure after the ack
    reconcile(led, at(10), {M: ()})
    assert state_of(led, "i-1") == OrderState.PENDING_CANCEL
    reconcile(led, at(20), {M: ()})
    o = led.order(IntentId("i-1"))
    assert (o.state, o.gone_at) == (OrderState.CANCELED, at(20))
    assert led.view().exposure(M) == 0.0


def test_no_place_while_cancel_pending(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    _cancel_ok(led, "i-1", at(1))
    with pytest.raises(PlaceRefused):
        place(led, "i-2", now=at(2))
    place(led, "i-3", market=M2, now=at(2))  # other markets are not blocked
    reconcile(led, at(10), {M: ()})
    reconcile(led, at(20), {M: ()})
    place(led, "i-4", now=at(21))
    assert state_of(led, "i-4") == OrderState.OPEN


def _reprice_pair(led: ledger_mod.OrderLedger) -> None:
    place(led, "i-bid", side="BUY_YES", price=400_000)
    place(led, "i-ask", side="BUY_NO", price=500_000)
    for i in ("i-bid", "i-ask"):
        _cancel_ok(led, i, at(1), tag="i-ask")  # tag = lowest IntentId of the pair ("i-ask" < "i-bid")


def test_reprice_non_blocking(tmp_path: Path) -> None:
    """The cancel phase returns at once; the market reads cancel_pending across ticks until the book misses
    both orders twice. Other markets keep trading meanwhile."""
    led, _ = new_ledger(tmp_path)
    _reprice_pair(led)
    assert led.view().repricing == {M: ("cancel_pending", IntentId("i-ask"))}
    place(led, "i-other", market=M2, now=at(2))
    reconcile(led, at(10), {M: (), M2: (bo("i-other"),)})
    assert led.view().repricing[M] == ("cancel_pending", IntentId("i-ask"))
    reconcile(led, at(20), {M: (), M2: (bo("i-other"),)})
    assert led.view().repricing == {M: ("ready", IntentId("i-ask"))}


def test_reprice_flag_lifecycle(tmp_path: Path) -> None:
    """none -> cancel_pending -> ready -> none; the cancel and the place records share the rid."""
    led, store = new_ledger(tmp_path)
    assert led.view().repricing == {}
    _reprice_pair(led)
    reconcile(led, at(10), {M: ()})
    reconcile(led, at(20), {M: ()})
    assert led.view().repricing == {M: ("ready", IntentId("i-ask"))}
    place(led, "i-new", now=at(21), rid="i-ask")
    led.reprice_finished(M, IntentId("i-ask"), "placed", at(21))
    assert led.view().repricing == {}
    cancel_rids = {d["rid"] for d in _ev(store, "order_cancel_pending")}
    place_rids = [d["rid"] for d in _ev(store, "order_create_pending") if d["intent"] == "i-new"]
    assert cancel_rids == {"i-ask"} and place_rids == ["i-ask"]


def test_reprice_two_sided(tmp_path: Path) -> None:
    """Bid gone, ask still PENDING_CANCEL -> still cancel_pending."""
    led, _ = new_ledger(tmp_path)
    _reprice_pair(led)
    ask = bo("i-ask", side="BUY_NO", price=500_000)
    reconcile(led, at(10), {M: (ask,)})
    reconcile(led, at(20), {M: (ask,)})
    assert state_of(led, "i-bid") == OrderState.CANCELED
    assert state_of(led, "i-ask") == OrderState.PENDING_CANCEL
    assert led.view().repricing == {M: ("cancel_pending", IntentId("i-ask"))}


def test_reprice_fill_during_cancel(tmp_path: Path) -> None:
    """FILLED counts as gone: the ask fills while its cancel is pending, the bid is cancelled -> ready."""
    led, _ = new_ledger(tmp_path)
    _reprice_pair(led)
    bid = bo("i-bid", side="BUY_YES", price=400_000)
    reconcile(led, at(10), {M: (bid, bo("i-ask", side="BUY_NO", price=500_000, filled=1.0))})
    assert state_of(led, "i-ask") == OrderState.FILLED
    reconcile(led, at(20), {M: ()})
    assert led.view().repricing == {M: ("cancel_pending", IntentId("i-ask"))}  # bid: one miss only
    reconcile(led, at(30), {M: ()})
    assert state_of(led, "i-bid") == OrderState.CANCELED
    assert led.view().repricing == {M: ("ready", IntentId("i-ask"))}
    assert led.view().inventory[M] == -0.5


def test_reprice_none_after_restart(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    _reprice_pair(led)
    assert M in led.view().repricing
    again = ledger_mod.OrderLedger(Policy(mode="PAPER"), store)
    assert again.view().repricing == {}


def test_reprice_cancel_rejected_clears(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    led.before_cancel(IntentId("i-1"), at(1), IntentId("i-1"))
    assert led.view().repricing == {M: ("cancel_pending", IntentId("i-1"))}
    back = led.on_cancel_result(IntentId("i-1"), SubmitResult(IntentId("i-1"), None, "REJECTED"), at(2))
    assert back == M  # no tagged order left: the agent logs Hold reprice_cancel_rejected
    o = led.order(IntentId("i-1"))
    assert (o.state, o.reprice_tag) == (OrderState.OPEN, None)
    assert led.view().repricing == {}


def test_reprice_cancel_rejected_one_of_two(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-bid", side="BUY_YES", price=400_000)
    place(led, "i-ask", side="BUY_NO", price=500_000)
    for i in ("i-bid", "i-ask"):
        led.before_cancel(IntentId(i), at(1), IntentId("i-ask"))
    back = led.on_cancel_result(IntentId("i-bid"), SubmitResult(IntentId("i-bid"), None, "REJECTED"), at(2))
    assert back is None  # the ask still carries the tag
    assert led.view().repricing == {M: ("cancel_pending", IntentId("i-ask"))}


def _ready_cleared(tmp_path: Path, outcome: str) -> None:
    led, _ = new_ledger(tmp_path)
    _reprice_pair(led)
    reconcile(led, at(10), {M: ()})
    reconcile(led, at(20), {M: ()})
    assert led.view().repricing == {M: ("ready", IntentId("i-ask"))}
    led.reprice_finished(M, IntentId("i-ask"), outcome, at(21))  # type: ignore[arg-type]
    assert led.view().repricing == {}


def test_reprice_ready_cleared_on_gate_drop(tmp_path: Path) -> None:
    _ready_cleared(tmp_path, "gate_drop")


def test_reprice_ready_cleared_on_would_cross(tmp_path: Path) -> None:
    _ready_cleared(tmp_path, "would_cross")


@pytest.mark.parametrize("outcome", ["placed", "hold", "stopped", "partial", "error"])
def test_reprice_ready_cleared_other_outcomes(tmp_path: Path, outcome: str) -> None:
    _ready_cleared(tmp_path, outcome)


# --- R24 --------------------------------------------------------------------------------------


def test_unknown_submit_no_retry(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", size=2.0, ack="UNKNOWN")
    assert state_of(led, "i-1") == OrderState.UNKNOWN_SUBMIT
    assert led.view().exposure(M) == 0.9
    with pytest.raises(PlaceRefused):
        place(led, "i-1", size=2.0)  # never retried blind with the same intent
    assert led.due_resends(at(600)) == []  # no resend path for a submit
    reconcile(led, at(10), {M: (bo("i-1", size=2.0),)})  # found by our IntentId
    assert state_of(led, "i-1") == OrderState.OPEN


# --- R106 -------------------------------------------------------------------------------------


def test_resend_old_cancel(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-old")
    place(led, "i-new")
    _cancel_ok(led, "i-old", at(0))
    _cancel_ok(led, "i-new", at(30))
    assert led.due_resends(at(59)) == []
    assert led.due_resends(at(60)) == [IntentId("i-old")]
    assert led.on_resend(IntentId("i-old"), at(60)) is False
    o = led.order(IntentId("i-old"))
    assert (o.cancel_sent_at, o.cancel_sends, o.state) == (at(60), 1, OrderState.PENDING_CANCEL)
    assert _ev(store, "order_cancel_resend") == [{"intent": "i-old", "n": 1}]


def _ticks(start: float, stop: float, step: float) -> Iterable[float]:
    t = start
    while t <= stop:
        yield t
        t += step


def test_resend_updates_sent_at(tmp_path: Path) -> None:
    """One resend per 60 s, not one per 10 s tick."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-1")
    _cancel_ok(led, "i-1", at(0))
    sent: list[float] = []
    for s in _ticks(10, 170, 10):
        for i in led.due_resends(at(s)):
            led.on_resend(i, at(s))
            sent.append(s)
    assert sent == [60, 120]


def test_unknown_submit_halts_not_failed(tmp_path: Path) -> None:
    """Not seen in gone_after_missed_reads (2) good reads, counted from pending_lookup_after_s (5 s) after send
    -> HALT unknown_submit, once; the order stays UNKNOWN_SUBMIT (exposure), never FAILED."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", size=2.0, ack="UNKNOWN")
    assert reconcile(led, at(2), {M: ()}) == []  # 2 s: not looked up yet
    assert reconcile(led, at(6), {M: ()}) == []  # miss 1
    problems = reconcile(led, at(16), {M: ()})  # miss 2
    assert [c for c, _ in problems] == ["unknown_submit"] and "i-1" in problems[0][1]
    assert state_of(led, "i-1") == OrderState.UNKNOWN_SUBMIT
    assert led.view().exposure(M) == 0.9
    assert reconcile(led, at(26), {M: ()}) == []  # reported once
    assert state_of(led, "i-1") == OrderState.UNKNOWN_SUBMIT


# --- R106 (halt) ------------------------------------------------------------------------------


def test_cancel_not_working_halts(tmp_path: Path) -> None:
    """3 resends, the order still in the book when the 4th is due -> problem cancel_not_working (the agent
    HALTs, test_halt_cause_rank); no 4th resend is due or recorded."""
    led, store = new_ledger(tmp_path)
    place(led, "i-1")
    _cancel_ok(led, "i-1", T0)
    for s in (60, 120, 180):
        assert led.due_resends(at(s)) == [IntentId("i-1")]
        assert led.on_resend(IntentId("i-1"), at(s)) is False
    assert reconcile(led, at(239), {M: (bo("i-1"),)}) == []  # not due yet
    assert led.due_resends(at(240)) == []
    problems = reconcile(led, at(240), {M: (bo("i-1"),)})
    assert [c for c, _ in problems] == ["cancel_not_working"] and "i-1" in problems[0][1]
    assert led.on_resend(IntentId("i-1"), at(240)) is True  # refused: nothing recorded, nothing sent
    assert [d["n"] for d in _ev(store, "order_cancel_resend")] == [1, 2, 3]
    assert reconcile(led, at(250), {M: (bo("i-1"),)}) == []  # reported once


def test_cancel_not_working_needs_the_book(tmp_path: Path) -> None:
    """A 4th due resend with the order no longer in the book is not cancel_not_working: the cancel worked."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(-1), {M: ()})  # the tick reads before it places: the R128 baseline is known
    place(led, "i-1")
    _cancel_ok(led, "i-1", T0)
    for s in (60, 120, 180):
        led.on_resend(IntentId("i-1"), at(s))
    assert reconcile(led, at(240), {M: ()}) == []
    assert reconcile(led, at(250), {M: ()}) == []
    assert state_of(led, "i-1") == OrderState.CANCELED


# --- R128 (fill inference) --------------------------------------------------------------------


def _gone(led: ledger_mod.OrderLedger, orders: tuple[object, ...], before: dict[object, float],
          after: dict[object, float]) -> list[tuple[str, str]]:
    """Seen at 5 s with positions `before`; missing at 15 s and 25 s with positions `after`."""
    reconcile(led, at(5), {M: orders}, positions=before)  # type: ignore[arg-type]
    assert reconcile(led, at(15), {M: ()}, positions=after) == []  # type: ignore[arg-type]
    return reconcile(led, at(25), {M: ()}, positions=after)  # type: ignore[arg-type]


def test_gone_with_growth_fills_once(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=1.0, price=450_000)
    assert _gone(led, (bo("i-1"),), {yes(): 0.25}, {yes(): 1.25}) == []
    o = led.order(IntentId("i-1"))
    assert (o.state, o.filled, o.gone_at) == (OrderState.FILLED, 1_000_000, at(25))
    assert reconcile(led, at(35), {M: ()}, positions={yes(): 1.25}) == []
    assert len(_ev(store, "fill")) == 1 and led.view().inventory[M] == 0.45
    again = ledger_mod.OrderLedger(Policy(mode="PAPER"), store)  # restart: the same id is already counted
    f = led.fills()[0]
    assert again.on_fill(f, at(40)) is False
    assert len(again.fills()) == 1 and again.view().inventory[M] == 0.45


def test_inferred_fill_uses_limit_price(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-1", side="BUY_NO", price=300_000, size=2.0)
    # 0.5 filled while open (shares_filled), then gone with the NO position up by the 1.5 rest
    assert _gone(led, (bo("i-1", side="BUY_NO", price=300_000, size=2.0, filled=0.5),), {no(): 0.5},
                 {no(): 2.0}) == []
    rows = _ev(store, "fill")
    assert [(r["shares"], r["price"]) for r in rows] == [(500_000, 300_000), (1_500_000, 300_000)]
    assert rows[1]["fill_id"] == fill_id(IntentId("i-1"), sh(2.0))
    assert led.entry_price(M) == pytest.approx(0.70)  # BUY_NO 30c = YES 70c
    assert led.view().inventory[M] == pytest.approx(-2 * 0.30)


def test_buy_no_grows_no_position(tmp_path: Path) -> None:
    """Our ask (BUY_NO) fills only into the NO position: YES growth does not count for it."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-ask", side="BUY_NO", price=300_000, size=1.0)
    reconcile(led, at(5), {M: (bo("i-ask", side="BUY_NO", price=300_000),)}, positions={})
    p15 = reconcile(led, at(15), {M: ()}, positions={yes(): 1.0})
    p25 = reconcile(led, at(25), {M: ()}, positions={yes(): 1.0})
    # YES grew with no YES order to explain it (HALT at once); then the ask leaves with no NO growth (HALT)
    assert [d for _, d in p15] == ["m-1 YES position grew 1000000 micro-shares with no order to explain it"]
    assert [c for c, _ in p25] == ["reconcile_mismatch"] and "i-ask" in p25[0][1]
    assert state_of(led, "i-ask") == OrderState.CANCELED and list(led.fills()) == []
    (tmp_path / "b").mkdir()
    led2, _ = new_ledger(tmp_path / "b")
    place(led2, "i-ask", side="BUY_NO", price=300_000, size=1.0)
    assert _gone(led2, (bo("i-ask", side="BUY_NO", price=300_000),), {}, {no(): 1.0}) == []
    assert state_of(led2, "i-ask") == OrderState.FILLED


def test_gone_no_growth_halts(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", size=1.0)
    problems = _gone(led, (bo("i-1"),), {yes(): 3.0}, {yes(): 3.0})
    assert [c for c, _ in problems] == ["reconcile_mismatch"] and "i-1" in problems[0][1]
    o = led.order(IntentId("i-1"))
    assert (o.state, o.filled) == (OrderState.CANCELED, 0.0)
    assert list(led.fills()) == []
    assert reconcile(led, at(35), {M: ()}, positions={yes(): 3.0}) == []  # reported once


def test_two_orders_gone_halts(tmp_path: Path) -> None:
    """Two of our orders on one market and side gone in one window: growth cannot be split -> HALT, no fill.
    An order on the other side in the same window is judged alone."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-a", size=1.0, price=400_000)
    place(led, "i-b", size=2.0, price=410_000)
    place(led, "i-n", side="BUY_NO", size=1.0, price=500_000)
    shown = (bo("i-a", price=400_000), bo("i-b", size=2.0, price=410_000), bo("i-n", side="BUY_NO", price=500_000))
    problems = _gone(led, shown, {}, {yes(): 3.0, no(): 1.0})
    assert [c for c, _ in problems] == ["reconcile_mismatch"]
    assert "i-a" in problems[0][1] and "i-b" in problems[0][1]
    assert (state_of(led, "i-a"), state_of(led, "i-b")) == (OrderState.CANCELED, OrderState.CANCELED)
    assert state_of(led, "i-n") == OrderState.FILLED
    assert [f.intent for f in led.fills()] == [IntentId("i-n")]


def test_two_gone_growth_not_reused(tmp_path: Path) -> None:
    """The growth of an unsplit window is not later taken as the fill of another order on the same side."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-a", size=1.0, price=400_000)
    place(led, "i-b", size=1.0, price=410_000)
    place(led, "i-c", size=1.0, price=420_000)
    c = bo("i-c", price=420_000)
    reconcile(led, at(5), {M: (bo("i-a", price=400_000), bo("i-b", price=410_000), c)}, positions={})
    reconcile(led, at(15), {M: (c,)}, positions={})
    # a and b gone with YES up 2.0 (cannot be split); c misses this read, so its baseline is from 15 s
    assert [x for x, _ in reconcile(led, at(25), {M: ()}, positions={yes(): 2.0})] == ["reconcile_mismatch"]
    problems = reconcile(led, at(35), {M: ()}, positions={yes(): 2.0})  # i-c gone, no growth of its own
    assert [x for x, _ in problems] == ["reconcile_mismatch"] and "i-c" in problems[0][1]
    assert list(led.fills()) == []


def test_fill_between_reads_not_growth_of_new_order(tmp_path: Path) -> None:
    """A fill counted after the last read and before a new place is not taken as the new order's growth."""
    led, _ = new_ledger(tmp_path)
    a = place(led, "i-a", size=1.0)
    reconcile(led, at(1), {M: (bo("i-a"),)}, positions={})
    led.on_fill(FillEvent(fill_id(a, sh(1.0)), a, M, "BUY_YES", sh(1.0), Micros(450_000), Usd(0.0)), at(2))
    place(led, "i-b", size=1.0, price=440_000, now=at(3))
    reconcile(led, at(11), {M: ()}, positions={yes(): 1.5})  # i-b miss 1
    problems = reconcile(led, at(21), {M: ()}, positions={yes(): 1.5})  # i-b gone: its own growth is 0.5
    assert [c for c, _ in problems] == ["reconcile_mismatch"]
    assert led.order(IntentId("i-b")).filled == 500_000


def test_partial_growth_partial_fill_then_halt(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=1.0, price=420_000)
    problems = _gone(led, (bo("i-1", price=420_000),), {yes(): 0.0}, {yes(): 0.3})
    assert [c for c, _ in problems] == ["reconcile_mismatch"]
    o = led.order(IntentId("i-1"))
    assert (o.state, o.filled) == (OrderState.CANCELED, 300_000)
    assert [(r["shares"], r["price"]) for r in _ev(store, "fill")] == [(300_000, 420_000)]


def test_counted_fills_are_not_growth(tmp_path: Path) -> None:
    """Position growth already explained by counted fills (another order's shares_filled) is not inferred."""
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", size=1.0)
    place(led, "i-2", size=1.0, price=440_000)
    reconcile(led, at(5), {M: (bo("i-1"), bo("i-2", price=440_000))}, positions={})
    # i-2 fills 1.0 (shown while open), i-1 leaves with no fill of its own: YES grew by i-2's 1.0 only
    reconcile(led, at(15), {M: (bo("i-2", price=440_000, filled=1.0),)}, positions={yes(): 1.0})
    problems = reconcile(led, at(25), {M: ()}, positions={yes(): 1.0})
    assert [c for c, _ in problems] == ["reconcile_mismatch"] and "i-1" in problems[0][1]
    assert state_of(led, "i-1") == OrderState.CANCELED


# --- wiring (R18 through the tick, R91) -------------------------------------------------------


def test_reconcile_mismatch_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """A mismatch found by the real ledger in Agent.tick -> RiskGate.halt("reconcile_mismatch"), never a Pull."""
    from test_tick import NOW, _build
    from walking_feeds import use_recorded_feeds

    from mercatrix.domain import Book, BookOrder, DecisionKind, Portfolio, Shares, StateChange
    from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET

    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    assert isinstance(ag.ledger, ledger_mod.OrderLedger)
    ag.ledger.before_send(IntentId("own-1"), WALKING_MARKET, "BUY_YES", Micros(450_000), Shares(1_000_000), 0.5, NOW)  # type: ignore[arg-type]
    halts: list[tuple[str, str]] = []
    real_halt = ag.risk.halt

    def halt(cause: str, detail: str) -> StateChange:
        halts.append((cause, detail))
        return real_halt(cause, detail)  # type: ignore[arg-type]

    monkeypatch.setattr(ag.risk, "halt", halt)

    class ConflictRead:
        def get_markets(self) -> list[object]:
            return [WALKING_PRISM_MARKET]

        def get_book(self, market: object) -> Book:  # same id, other price: one id, two orders
            o = BookOrder(IntentId("own-1"), "0.0.1", "BUY_YES", Micros(460_000), Shares(1_000_000), Shares(0), Shares(1_000_000), None)
            return Book(WALKING_MARKET, (o,), NOW)

        def get_portfolio(self, evm_address: str) -> Portfolio:
            return Portfolio((), {}, True)

    ag.read = ConflictRead()  # type: ignore[assignment]
    out = ag.tick(NOW)
    assert [c for c, _ in halts] == ["reconcile_mismatch"]
    assert "own-1" in halts[0][1]
    assert DecisionKind.PULL not in [d.kind for d in out]


def test_no_stub_ledger() -> None:
    """R91: the ledger module is real."""
    assert not hasattr(ledger_mod, "STUB")
