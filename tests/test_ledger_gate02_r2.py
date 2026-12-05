"""Gate 02 round 2: a crash between the `fill` append and the `order_final` append, the F2 restart variant, and
the reviewer's pool regression cases (restarts, absorb then fill, shrink then growth, two keys)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from ledger_helpers import M, at, bo, new_ledger, no, place, reconcile, sh, state_of, yes

from mercatrix.domain import LIVE_STATES, IntentId, OrderState, SubmitResult
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore, StoreEvent


def _restart(store: SqliteStore) -> OrderLedger:
    return OrderLedger(Policy(mode="PAPER"), store)


class CrashOnFinal(SqliteStore):
    armed = False

    def append(self, e: StoreEvent) -> None:
        if self.armed and e.kind == "order_final":
            raise RuntimeError("process killed between the fill and order_final")
        super().append(e)


def _crash_after_full_fill(tmp_path: Path) -> CrashOnFinal:
    """The book shows the order fully filled; the fill is stored; the process dies before order_final."""
    store = CrashOnFinal(str(tmp_path / "s.sqlite"))
    led = OrderLedger(Policy(mode="PAPER"), store)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    reconcile(led, at(5), {M: (bo("a"),)}, positions={})
    store.armed = True
    try:
        reconcile(led, at(11), {M: (bo("a", filled=1.0),)}, positions={yes(): 1.0})
    except RuntimeError:
        pass
    store.armed = False
    assert [e.data["intent"] for e in store.events("fill")] == ["a"]
    assert list(store.events("order_final")) == []
    return store


def test_crash_between_fill_and_final_rebuilds_finished(tmp_path: Path) -> None:
    store = _crash_after_full_fill(tmp_path)
    led = _restart(store)
    o = led.order(IntentId("a"))
    assert (o.state, o.filled) == (OrderState.FILLED, sh(1.0))  # rebuilt finished, not live
    assert [e.data["state"] for e in store.events("order_final")] == ["FILLED"]  # the missing final, at startup
    out = [p for k in range(5) for p in reconcile(led, at(100 + 10 * k), {M: ()}, positions={yes(): 1.0})]
    assert out == []
    assert led.position(M) == sh(1.0)
    assert led.order(IntentId("a")).state not in LIVE_STATES
    assert led.view().exposure(M) == 0.45  # the position only; no resting order left


def test_filled_order_never_blocks_place_after_restart(tmp_path: Path) -> None:
    """The startup cancel-all must not see the filled order, so no PENDING_CANCEL can wedge the market (R23)."""
    store = _crash_after_full_fill(tmp_path)
    led = _restart(store)
    assert led.order(IntentId("a")).state == OrderState.FILLED
    assert led.cancel_all_ids() == []
    for i in led.cancel_all_ids():  # the startup cancel-all (R27) sends one cancel per live id: none here
        led.before_cancel(i, at(100))
    assert led.order(IntentId("a")).state == OrderState.FILLED  # never PENDING_CANCEL
    assert not led.view().cancel_pending(M)
    for k in range(3):
        reconcile(led, at(110 + 10 * k), {M: ()}, positions={yes(): 1.0})
    place(led, "c", size=1.0, now=at(300))  # no PlaceRefused
    assert state_of(led, "c") == OrderState.OPEN


def test_live_full_order_finishes_after_inference(tmp_path: Path) -> None:
    """Defence in depth (white box): an order that is live but already full (filled == size; the crash state) is
    gone; the inferred fill is a duplicate (rest 0), yet the order ends FILLED and no HALT comes."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    i = place(led, "a", size=1.0, now=at(1))
    reconcile(led, at(5), {M: (bo("a", filled=1.0),)}, positions={yes(): 1.0})
    led._orders[i] = dataclasses.replace(led.order(i), state=OrderState.PARTIAL)  # the crash state
    p = reconcile(led, at(15), {M: ()}, positions={yes(): 1.0}) + reconcile(led, at(25), {M: ()},
                                                                           positions={yes(): 1.0})
    assert p == []
    assert led.order(i).state == OrderState.FILLED
    assert led.position(M) == sh(1.0)


def test_restart_no_growth_halts(tmp_path: Path) -> None:
    """F2 restart variant (attack a2): restart with an old YES position; the first read of the run fails; the agent
    places; the venue cancels it (no growth). No growth -> HALT, no fill."""
    led, store = new_ledger(tmp_path)
    place(led, "old", size=1.0)
    reconcile(led, at(1), {M: (bo("old", filled=1.0),)}, positions={yes(): 1.0})
    assert state_of(led, "old") == OrderState.FILLED
    led2 = _restart(store)
    assert led2.position(M) == sh(1.0)
    led2.on_read_failed()
    place(led2, "new", size=1.0, now=at(100))
    p = reconcile(led2, at(110), {M: ()}, positions={yes(): 1.0}) + reconcile(led2, at(120), {M: ()},
                                                                             positions={yes(): 1.0})
    assert [c for c, _ in p] == ["reconcile_mismatch"]
    assert led2.position(M) == sh(1.0)
    assert led2.order(IntentId("new")).filled == 0


def test_fill_while_down_double_restart(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={no(): 0.5})  # first-ever read: offset NO 0.5
    place(led, "a", side="BUY_NO", price=300_000, size=1.0, now=at(1))
    reconcile(led, at(5), {M: (bo("a", side="BUY_NO", price=300_000, filled=0.25),)}, positions={no(): 0.75})
    led = _restart(store)
    led = _restart(store)  # double restart, no read between
    p1 = reconcile(led, at(100), {M: ()}, positions={no(): 1.5})
    led = _restart(store)  # restart between miss 1 and miss 2
    p2 = reconcile(led, at(110), {M: ()}, positions={no(): 1.5})
    p3 = reconcile(led, at(120), {M: ()}, positions={no(): 1.5})
    led = _restart(store)
    p4 = reconcile(led, at(130), {M: ()}, positions={no(): 1.5})
    assert p1 + p2 + p3 + p4 == []
    assert sum(f.shares for f in led.fills()) == sh(1.0) and led.view().orders == ()
    assert led.position(M) == -sh(1.0)


def test_absorb_then_real_fill_then_restart(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    p1 = reconcile(led, at(10), {M: ()}, positions={yes(): 1.0})  # outside trade: HALT, absorbed
    assert [c for c, _ in p1] == ["reconcile_mismatch"]
    place(led, "b", size=1.0, now=at(11))
    reconcile(led, at(15), {M: (bo("b"),)}, positions={yes(): 1.0})
    p2 = reconcile(led, at(25), {M: ()}, positions={yes(): 2.0})
    p3 = reconcile(led, at(35), {M: ()}, positions={yes(): 2.0})
    led = _restart(store)
    p4 = reconcile(led, at(45), {M: ()}, positions={yes(): 2.0})
    assert p2 + p3 + p4 == [] and led.position(M) == sh(1.0)


def test_shrink_absorbed_then_growth_claimed(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={yes(): 2.0})
    p1 = reconcile(led, at(10), {M: ()}, positions={yes(): 1.0})
    assert [c for c, _ in p1] == ["reconcile_mismatch"]
    place(led, "a", size=1.0, now=at(11))
    reconcile(led, at(15), {M: (bo("a"),)}, positions={yes(): 1.0})
    led = _restart(store)
    p2 = reconcile(led, at(25), {M: ()}, positions={yes(): 2.0}) + reconcile(led, at(35), {M: ()},
                                                                            positions={yes(): 2.0})
    assert p2 == [] and state_of(led, "a") == OrderState.FILLED and led.position(M) == sh(1.0)


def test_two_keys_one_market(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "y", size=1.0, now=at(1))
    place(led, "n", side="BUY_NO", price=300_000, size=2.0, now=at(1))
    reconcile(led, at(5), {M: (bo("y"), bo("n", side="BUY_NO", price=300_000, size=2.0))}, positions={})
    p = reconcile(led, at(15), {M: ()}, positions={yes(): 1.0, no(): 2.0})
    p += reconcile(led, at(25), {M: ()}, positions={yes(): 1.0, no(): 2.0})
    assert p == [] and state_of(led, "y") == state_of(led, "n") == OrderState.FILLED
    assert led.position(M) == sh(1.0) - sh(2.0)


def test_cancel_ack_types_ok() -> None:
    assert SubmitResult(IntentId("x"), None, "ACCEPTED").status == "ACCEPTED"
