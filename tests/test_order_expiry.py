"""Ticket 39: Prism removes an order at its signed deadline (the wire signs now + 900 s). An order that vanishes at that
deadline with no cancel sent and no fill is an expiry, never a reconcile_mismatch HALT. Before the deadline, or with
unexplained growth, it is judged exactly as before."""

from __future__ import annotations

from pathlib import Path

from ledger_helpers import T0, M, at, bo, new_ledger, place, reconcile, state_of, yes

from mercatrix.domain import IntentId, OrderState
from mercatrix.ledger import OrderLedger
from mercatrix.venue.prism_order_wire import DEFAULT_TTL_S

TTL = float(DEFAULT_TTL_S)
assert TTL == 900  # the wire's lifetime; the ledger is given this same constant by the agent


def _vanish(led: OrderLedger, orders: tuple[object, ...], first_miss: float, before: dict[object, float],
            after: dict[object, float]) -> list[tuple[str, str]]:
    """Seen at 5 s with `before`; missing at `first_miss` and 10 s later with `after` (two good reads: R128)."""
    reconcile(led, at(5), {M: orders}, positions=before)  # type: ignore[arg-type]
    assert reconcile(led, at(first_miss), {M: ()}, positions=after) == []  # type: ignore[arg-type]
    return reconcile(led, at(first_miss + 10), {M: ()}, positions=after)  # type: ignore[arg-type]


def test_vanish_before_the_deadline_still_halts(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    led.order_ttl_s = TTL
    place(led, "i-1", size=1.0)
    problems = _vanish(led, (bo("i-1"),), 15, {yes(): 3.0}, {yes(): 3.0})
    assert [c for c, _ in problems] == ["reconcile_mismatch"] and "i-1" in problems[0][1]
    assert state_of(led, "i-1") == OrderState.CANCELED and led.take_expired() == []


def test_vanish_at_the_deadline_is_an_expiry_not_a_halt(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    led.order_ttl_s = TTL
    place(led, "i-1", size=1.0)
    assert _vanish(led, (bo("i-1"),), TTL + 10, {yes(): 3.0}, {yes(): 3.0}) == []
    o = led.order(IntentId("i-1"))
    assert (o.state, o.filled) == (OrderState.CANCELED, 0)
    assert list(led.fills()) == []  # no inferred fill
    assert led.take_expired() == [IntentId("i-1")] and led.take_expired() == []  # one note, drained once
    assert reconcile(led, at(TTL + 30), {M: ()}, positions={yes(): 3.0}) == []


def test_the_30_second_slack_is_exact(tmp_path: Path) -> None:
    """The judging read is the second missed read, 10 s after the first miss: 870 s counts, 860 s and 800 s do not."""
    led, _ = new_ledger(tmp_path)
    led.order_ttl_s = TTL
    place(led, "i-1", size=1.0)
    assert _vanish(led, (bo("i-1"),), TTL - 40, {}, {}) == []  # judged at 870 s = deadline - 30 s
    assert led.take_expired() == [IntentId("i-1")]
    for n, first_miss in (("b", TTL - 50), ("c", TTL - 100)):  # judged at 860 s and at 810 s
        (tmp_path / n).mkdir()
        other, _ = new_ledger(tmp_path / n)
        other.order_ttl_s = TTL
        place(other, "i-1", size=1.0)
        assert [c for c, _ in _vanish(other, (bo("i-1"),), first_miss, {}, {})] == ["reconcile_mismatch"]
        assert other.take_expired() == []


def test_vanish_after_the_deadline_with_growth_takes_the_existing_path(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    led.order_ttl_s = TTL
    place(led, "i-1", size=1.0)
    problems = _vanish(led, (bo("i-1"),), TTL + 10, {yes(): 0.0}, {yes(): 0.5})  # YES grew 0.5 of the 1.0 open
    assert [c for c, _ in problems] == ["reconcile_mismatch"] and led.take_expired() == []
    assert sum(f.shares for f in led.fills()) == 500_000  # the growth is an inferred fill, as before


def test_two_quotes_expiring_together_are_no_problem(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    led.order_ttl_s = TTL
    place(led, "i-b", size=1.0, price=400_000)
    place(led, "i-a", side="BUY_NO", size=1.0, price=300_000)
    shown = (bo("i-b", price=400_000), bo("i-a", side="BUY_NO", price=300_000))
    assert _vanish(led, shown, TTL + 10, {}, {}) == []
    assert sorted(led.take_expired()) == ["i-a", "i-b"]
    assert (state_of(led, "i-a"), state_of(led, "i-b")) == (OrderState.CANCELED, OrderState.CANCELED)


def test_a_cancel_pending_order_is_not_an_expiry(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    led.order_ttl_s = TTL
    place(led, "i-1", size=1.0)
    reconcile(led, at(5), {M: (bo("i-1"),)}, positions={})
    led.before_cancel(IntentId("i-1"), at(6))  # our cancel is out: the old rules (fill-then-cancel) apply
    assert reconcile(led, at(TTL + 10), {M: ()}, positions={}) == []
    reconcile(led, at(TTL + 20), {M: ()}, positions={})
    assert led.take_expired() == [] and state_of(led, "i-1") == OrderState.CANCELED


def test_no_ttl_means_no_expiry_rule(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)  # PAPER and tests: order_ttl_s is None
    place(led, "i-1", size=1.0)
    problems = _vanish(led, (bo("i-1"),), TTL + 10, {yes(): 3.0}, {yes(): 3.0})
    assert [c for c, _ in problems] == ["reconcile_mismatch"]


def test_restart_rebuild_keeps_the_deadline_from_the_store(tmp_path: Path) -> None:
    led, store = new_ledger(tmp_path)
    place(led, "i-1", size=1.0, now=T0)  # the order_create_pending event is stamped T0; no TTL is stored anywhere
    led2 = OrderLedger(led.policy, store, TTL)  # a restart: rebuilt from the Store, with the wire's TTL given again
    o = led2.order(IntentId("i-1"))
    assert o.created_at == T0  # the deadline is created_at + TTL, so it survives the restart
    reconcile(led2, at(5), {M: (bo("i-1"),)}, positions={})  # shown once: no longer blind
    assert reconcile(led2, at(TTL + 10), {M: ()}, positions={}) == []
    assert reconcile(led2, at(TTL + 20), {M: ()}, positions={}) == []
    assert led2.take_expired() == [IntentId("i-1")] and state_of(led2, "i-1") == OrderState.CANCELED



# --- through the agent loop ---------------------------------------------------------------------------------------


def test_agent_expiry_prints_one_line_does_not_halt_and_quotes_again(tmp_path: Path, monkeypatch: object,
                                                                      no_network: None) -> None:
    import io
    from datetime import timedelta

    import pytest
    from test_live_startup import _agent_on
    from test_tick import NOW, ApproveAll, HoldAll, Proceed, QuoteStrategy, _records

    from mercatrix import review as review_mod
    from mercatrix.termlog import TermPrinter
    from mercatrix.venue.fake import FakePrism
    from mercatrix.venue.prism_read import StubPrismRead

    mp = monkeypatch
    assert isinstance(mp, pytest.MonkeyPatch)
    fake = FakePrism(upstream=StubPrismRead())
    ag, _ = _agent_on(fake, tmp_path, mp, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    mp.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    ag.ledger.order_ttl_s = TTL
    t = [NOW]
    ag.read.inner.clock = lambda: t[0]  # type: ignore[attr-defined]  # the book read time moves with the test clock
    out = io.StringIO()
    ag.line_printer = TermPrinter(out, True, False)
    ag.tick(t[0])
    placed = [p.tx_id for p in fake.places]
    assert len(placed) == 2
    for own in fake._own.values():  # the venue removes our orders at their deadline; we sent no cancel
        own.state = "CANCELED"
    ag.strategy = HoldAll()  # only the expiry is under test until the last tick
    for secs in (TTL + 5, TTL + 15, TTL + 25):
        t[0] = NOW + timedelta(seconds=secs)
        ag.tick(t[0])
    assert out.getvalue().count("order expired at its deadline, no fill") == 2  # one line per order
    assert [r for r in _records(tmp_path) if r["k"] == "state"] == []  # no HALT, no state record
    assert ag.risk.state()[0].value == "ACTIVE"
    assert [o for o in ag.ledger.view().orders] == []  # the expired orders are gone from the live view
    ag.strategy = QuoteStrategy()  # the next tick quotes again
    t[0] = NOW + timedelta(seconds=TTL + 35)
    ag.tick(t[0])
    assert len(fake.places) == 4 and fake.cancels == []
