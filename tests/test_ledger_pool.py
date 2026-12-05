"""R128 pool (02 fix round, agreed design): one unattributed growth pool per key, rebuilt on restart from the
Store alone: the stored offset (written once, at the account's first-ever good read), all fills (claims are
fills), HALT absorptions, and the orders still open in the Store."""

from __future__ import annotations

from pathlib import Path

from ledger_helpers import M, at, bo, new_ledger, no, place, reconcile, sh, state_of, yes

from mercatrix.domain import IntentId, OrderState, SubmitResult
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore


def _restart(store: SqliteStore) -> OrderLedger:
    return OrderLedger(Policy(mode="PAPER"), store)


def _cancel(led: OrderLedger, intent: str, s: float) -> None:
    i = IntentId(intent)
    led.before_cancel(i, at(s))
    led.on_cancel_result(i, SubmitResult(i, None, "ACCEPTED"), at(s))


def test_offset_written_once(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={yes(): 3.0})  # the account's first-ever good read
    reconcile(led, at(10), {M: ()}, positions={yes(): 3.0})
    again = _restart(store)
    reconcile(again, at(20), {M: ()}, positions={yes(): 3.0})
    rows = [e.data for e in store.events("position_offset")]
    assert len(rows) == 1
    assert rows[0]["offsets"] == [["m-1", "YES", 3_000_000]]


def test_pool_rebuilt_after_restart(tmp_path: Path) -> None:
    """A restart between the growth and the claim gives the same outcome as no restart."""
    outcomes = []
    for restart in (False, True):
        d = tmp_path / str(restart)
        d.mkdir()
        led, store = new_ledger(d)
        reconcile(led, at(0), {M: ()}, positions={})
        place(led, "a", size=1.0, price=420_000, now=at(1))
        reconcile(led, at(5), {M: (bo("a", price=420_000),)}, positions={})
        assert reconcile(led, at(15), {M: ()}, positions={yes(): 1.0}) == []  # filled at the venue, missed once
        if restart:
            led = _restart(store)
            assert state_of(led, "a") == OrderState.OPEN  # still open in the Store: rebuilt
        problems = [p for s in (25, 35) for p in reconcile(led, at(s), {M: ()}, positions={yes(): 1.0})]
        o = led.order(IntentId("a"))
        outcomes.append((problems, o.state, o.filled, [(f.shares, f.price) for f in led.fills()],
                         led.position(M)))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0] == ([], OrderState.FILLED, sh(1.0), [(sh(1.0), 420_000)], sh(1.0))


def test_fill_while_down_attributed_on_restart(tmp_path: Path) -> None:
    """Run 1 leaves the ask open and stops. The venue fills it while the agent is down. Run 2 attributes the NO
    growth to that order (a per-run offset would have swallowed it)."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "ask", side="BUY_NO", price=300_000, size=2.0, now=at(1))
    reconcile(led, at(5), {M: (bo("ask", side="BUY_NO", price=300_000, size=2.0),)}, positions={})
    run2 = _restart(store)
    p = [x for s in (100, 110) for x in reconcile(run2, at(s), {M: ()}, positions={no(): 2.0})]
    assert p == []
    o = run2.order(IntentId("ask"))
    assert (o.state, o.filled) == (OrderState.FILLED, sh(2.0))
    assert run2.position(M) == -sh(2.0)
    assert len(list(store.events("position_offset"))) == 1


def test_unexplained_growth_at_startup_halts(tmp_path: Path) -> None:
    """Growth since the last run with no order of the previous run to explain it -> HALT at the first read,
    before any quote; the growth is absorbed, so no later order can claim it."""
    led, store = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={yes(): 1.0})
    run2 = _restart(store)
    p = reconcile(run2, at(100), {M: ()}, positions={yes(): 1.5})
    assert [c for c, _ in p] == ["reconcile_mismatch"]
    assert reconcile(run2, at(110), {M: ()}, positions={yes(): 1.5}) == []  # absorbed, reported once
    place(run2, "b", size=1.0, now=at(111))
    p2 = [x for s in (120, 130) for x in reconcile(run2, at(s), {M: ()}, positions={yes(): 1.5})]
    assert [c for c, _ in p2] == ["reconcile_mismatch"]  # b left with no growth of its own
    assert run2.order(IntentId("b")).filled == 0
    run3 = _restart(store)  # the absorption is a Store event: a restart does not bring the growth back
    assert reconcile(run3, at(200), {M: ()}, positions={yes(): 1.5}) == []


def test_position_shrink_halts(tmp_path: Path) -> None:
    """The YES position drops below what counted fills explain -> HALT. The negative pool is absorbed, so it
    never cancels later growth: a later fill of 0.6 is still found."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "a", size=1.0, now=at(1))
    reconcile(led, at(5), {M: (bo("a", filled=1.0),)}, positions={yes(): 1.0})
    assert state_of(led, "a") == OrderState.FILLED
    p = reconcile(led, at(15), {M: ()}, positions={yes(): 0.4})
    assert [c for c, _ in p] == ["reconcile_mismatch"] and "shr" in p[0][1]
    place(led, "b", size=1.0, now=at(16))
    reconcile(led, at(20), {M: (bo("b"),)}, positions={yes(): 0.4})
    _cancel(led, "b", 21)
    p2 = [x for s in (30, 40) for x in reconcile(led, at(s), {M: ()}, positions={yes(): 1.0})]
    assert p2 == []  # b: fill 0.6 then cancel, the normal case
    assert led.order(IntentId("b")).filled == sh(0.6)


def test_unexplained_growth_mid_run_halts(tmp_path: Path) -> None:
    """Growth on a key with no missing order to explain it (an outside trade) -> HALT at once, absorbed."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    p = reconcile(led, at(10), {M: ()}, positions={yes(): 0.7})
    assert [c for c, _ in p] == ["reconcile_mismatch"]
    assert reconcile(led, at(20), {M: ()}, positions={yes(): 0.7}) == []


def test_pending_order_missing_within_lookup_explains_growth(tmp_path: Path) -> None:
    """An UNKNOWN_SUBMIT order fills in full and leaves the book within pending_lookup_after_s (its miss is not
    counted yet). It is still missing in this read, so the growth is explained: no HALT."""
    led, _ = new_ledger(tmp_path)
    reconcile(led, at(0), {M: ()}, positions={})
    place(led, "u", size=1.0, ack="UNKNOWN", now=at(0))
    assert reconcile(led, at(1), {M: ()}, positions={yes(): 1.0}) == []
    assert led.order(IntentId("u")).missed_reads == 0
