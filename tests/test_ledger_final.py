"""Gate 02 final round: a restarted ledger refuses an intent id the Store already holds, plus the money test gaps
(HALT absorption, gone pairs, restart rebuild paths, summed absorptions)."""

from __future__ import annotations

from pathlib import Path

import pytest
from ledger_helpers import M, at, bo, new_ledger, place, reconcile, sh, state_of, yes

from mercatrix.domain import LIVE_STATES, IntentId, Micros, OrderState, Prob, SubmitResult
from mercatrix.ledger import IntentReused, OrderLedger
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore


def _restart(store: SqliteStore) -> OrderLedger:
    return OrderLedger(Policy(mode="PAPER"), store)


def _cancel(led: OrderLedger, intent: str, s: float) -> None:
    i = IntentId(intent)
    led.before_cancel(i, at(s))
    led.on_cancel_result(i, SubmitResult(i, None, "ACCEPTED"), at(s))


# --- 1. product: reused intent ids after a restart --------------------------------------------------------


def _finished_three(tmp_path: Path) -> SqliteStore:
    """Store with one FAILED, one CANCELED and one FILLED order."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "failed", ack="REJECTED", now=at(1))
    place(led, "canceled", now=at(1))
    place(led, "filled", price=400_000, now=at(1))
    reconcile(led, at(5), {M: (bo("canceled"), bo("filled", price=400_000, filled=1.0))}, positions={yes(): 1.0})
    _cancel(led, "canceled", 6)
    reconcile(led, at(15), {M: ()}, positions={yes(): 1.0})
    reconcile(led, at(25), {M: ()}, positions={yes(): 1.0})
    assert [state_of(led, i) for i in ("failed", "canceled", "filled")] == [
        OrderState.FAILED, OrderState.CANCELED, OrderState.FILLED]
    return store


@pytest.mark.parametrize("intent", ["failed", "canceled", "filled", "live"])
def test_before_send_refuses_known_intent_after_restart(tmp_path: Path, intent: str) -> None:
    """R16: an intent id the Store already holds, in any state, is one id for two orders: before_send refuses it
    (nothing is recorded, nothing can be sent) and the next reconcile returns a reconcile_mismatch (HALT), once."""
    store = _finished_three(tmp_path)
    led0 = _restart(store)
    place(led0, "live", now=at(30))  # still live in the Store at the next restart
    led = _restart(store)
    with pytest.raises(IntentReused):
        place(led, intent, now=at(100))
    assert [e.data["intent"] for e in store.events("order_create_pending")].count(intent) == 1
    p = reconcile(led, at(110), {M: (bo("live"),)}, positions={yes(): 1.0})
    assert [c for c, _ in p] == ["reconcile_mismatch"] and intent in p[0][1]
    assert reconcile(led, at(120), {M: (bo("live"),)}, positions={yes(): 1.0}) == []


# --- 2. HALT absorption -----------------------------------------------------------------------------------


def test_halt_absorbs_unattributed_growth(tmp_path: Path) -> None:
    """Growth over a gone order's remainder: the order takes its remainder, the HALT absorbs the excess, and a later
    order on the key that leaves with no growth of its own does NOT take the excess."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    reconcile(led, at(5), {M: (bo("a"),)}, positions={})
    reconcile(led, at(15), {M: ()}, positions={yes(): 1.5})
    p = reconcile(led, at(25), {M: ()}, positions={yes(): 1.5})
    assert [c for c, _ in p] == ["reconcile_mismatch"] and "over" in p[0][1]
    assert [e.data["shares"] for e in store.events("pool_absorb")] == [sh(0.5)]
    place(led, "b", size=1.0, now=at(26))
    p2 = [x for s in (35, 45) for x in reconcile(led, at(s), {M: ()}, positions={yes(): 1.5})]
    assert [c for c, _ in p2] == ["reconcile_mismatch"]  # b left with no growth of its own
    assert led.order(IntentId("b")).filled == 0
    assert led.position(M) == sh(1.0)


# --- 3. gone pairs on one key ---------------------------------------------------------------------------


def _pair(led: OrderLedger, cancel_both: bool) -> None:
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    place(led, "b", size=1.0, price=440_000, now=at(1))
    reconcile(led, at(5), {M: (bo("a"), bo("b", price=440_000))}, positions={})
    _cancel(led, "a", 6)
    if cancel_both:
        _cancel(led, "b", 6)


def test_mixed_open_and_pending_cancel_pair_gone_no_growth_halts(tmp_path: Path) -> None:
    """One OPEN and one PENDING_CANCEL gone in one window with no growth: the OPEN one had no cancel sent, so this
    is a HALT (quiet only when every order of the pair was PENDING_CANCEL)."""
    led, _ = new_ledger(tmp_path)
    _pair(led, cancel_both=False)
    p = reconcile(led, at(15), {M: ()}, positions={}) + reconcile(led, at(25), {M: ()}, positions={})
    assert [c for c, _ in p] == ["reconcile_mismatch"]
    assert (state_of(led, "a"), state_of(led, "b")) == (OrderState.CANCELED, OrderState.CANCELED)


def test_pending_cancel_pair_gone_no_growth_is_quiet(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    _pair(led, cancel_both=True)
    p = reconcile(led, at(15), {M: ()}, positions={}) + reconcile(led, at(25), {M: ()}, positions={})
    assert p == []
    assert (state_of(led, "a"), state_of(led, "b")) == (OrderState.CANCELED, OrderState.CANCELED)


def test_pending_cancel_pair_gone_with_growth_halts(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    _pair(led, cancel_both=True)
    p = reconcile(led, at(15), {M: ()}, positions={yes(): 0.5}) + reconcile(led, at(25), {M: ()},
                                                                           positions={yes(): 0.5})
    assert [c for c, _ in p] == ["reconcile_mismatch"] and "cannot be split" in p[0][1]
    assert list(led.fills()) == []
    assert [e.data["shares"] for e in store.events("pool_absorb")] == [sh(0.5)]


# --- 4. restart rebuild paths ---------------------------------------------------------------------------


def test_restart_restores_offset_rows(tmp_path: Path) -> None:
    """The stored offset is used after a restart (not recomputed): growth while down with no order -> HALT."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={yes(): 3.0})
    again = _restart(store)
    p = reconcile(again, at(100), {M: ()}, positions={yes(): 3.5})
    assert [c for c, _ in p] == ["reconcile_mismatch"]
    assert len(list(store.events("position_offset"))) == 1


def test_restart_keeps_finished_orders_finished(tmp_path: Path) -> None:
    store = _finished_three(tmp_path)
    led = _restart(store)
    assert led.view().orders == ()
    assert led.cancel_all_ids() == []
    assert {e.data["intent"]: e.data["state"] for e in store.events("order_final")} == {
        "failed": "FAILED", "canceled": "CANCELED", "filled": "FILLED"}


def test_restart_rebuilds_cancel_state(tmp_path: Path) -> None:
    """PENDING_CANCEL comes back with its last send time and resend count; a REJECTED cancel comes back OPEN."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "pc", now=at(1))
    place(led, "rej", price=440_000, now=at(1))
    _cancel(led, "pc", 2)
    assert led.on_resend(IntentId("pc"), at(62)) is False
    assert led.on_resend(IntentId("pc"), at(122)) is False
    led.before_cancel(IntentId("rej"), at(3))
    led.on_cancel_result(IntentId("rej"), SubmitResult(IntentId("rej"), None, "REJECTED"), at(3))
    again = _restart(store)
    pc, rej = again.order(IntentId("pc")), again.order(IntentId("rej"))
    assert (pc.state, pc.cancel_sent_at, pc.cancel_sends) == (OrderState.PENDING_CANCEL, at(122), 2)
    assert (rej.state, rej.cancel_sent_at, rej.cancel_sends) == (OrderState.OPEN, None, 0)
    assert again.view().repricing == {}  # no reprice tag survives (R23)
    assert again.due_resends(at(182)) == [IntentId("pc")]


def test_restart_rebuilds_unknown_states(tmp_path: Path) -> None:
    """An UNKNOWN ack and a lost ack (no ack event) both come back UNKNOWN_SUBMIT, live, with their size."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "unk", ack="UNKNOWN", size=2.0, now=at(1))
    place(led, "lost", ack=None, size=3.0, now=at(1))
    again = _restart(store)
    for i, size in (("unk", 2.0), ("lost", 3.0)):
        o = again.order(IntentId(i))
        assert (o.state, o.size, o.filled) == (OrderState.UNKNOWN_SUBMIT, sh(size), 0)
        assert o.state in LIVE_STATES
    assert again.view().exposure(M) == pytest.approx(5 * 0.45)


def test_finish_writes_order_final_first(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", now=at(1))
    _cancel(led, "a", 2)
    reconcile(led, at(15), {M: ()}, positions={})
    assert list(store.events("order_final")) == []
    reconcile(led, at(25), {M: ()}, positions={})
    assert [(e.data["intent"], e.data["state"], e.data["filled"]) for e in store.events("order_final")] == [
        ("a", "CANCELED", 0)]


def test_restart_sums_absorptions(tmp_path: Path) -> None:
    """Two HALT absorptions (+0.5, then +0.3) are both replayed: after a restart the pool is zero (no HALT)."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    assert reconcile(led, at(10), {M: ()}, positions={yes(): 0.5}) != []
    assert reconcile(led, at(20), {M: ()}, positions={yes(): 0.8}) != []
    assert [e.data["shares"] for e in store.events("pool_absorb")] == [sh(0.5), sh(0.3)]
    again = _restart(store)
    assert reconcile(again, at(100), {M: ()}, positions={yes(): 0.8}) == []


def test_place_helper_types() -> None:
    assert Micros(1) == 1 and Prob(0.5) == 0.5
