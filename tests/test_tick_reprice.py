"""Ticket 2 wiring in Agent.tick: one HALT per tick with the cause by rank (R18, Q-02-1), and every `ready`
market ends its Reprice in the same tick, whatever the place phase did (R23, Q-02-4)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_tick import NOW, ApproveAll, HoldAll, Proceed, _build
from test_tick_money_path import DropAll
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix.domain import (
    Book,
    BookOrder,
    CauseTag,
    Decision,
    DecisionKind,
    IntentId,
    MarketId,
    MarketView,
    Micros,
    OrderState,
    Portfolio,
    PrismMarket,
    Prob,
    QuotePair,
    Shares,
    StateChange,
    SubmitResult,
    TradingState,
    Usd,
)
from mercatrix.ledger import OrderLedger, halt_cause
from mercatrix.policy import Policy
from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET

TAG = IntentId("i-ask")


def _t(s: float) -> datetime:
    return NOW + timedelta(seconds=s)


class OneBookRead:
    """The walking market with a fixed own-order book."""

    def __init__(self, orders: tuple[BookOrder, ...] = ()) -> None:
        self.orders = orders
        self.at = NOW

    def get_markets(self) -> list[PrismMarket]:
        return [WALKING_PRISM_MARKET]

    def get_book(self, market: MarketId) -> Book:
        return Book(WALKING_MARKET, self.orders, self.at)

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return Portfolio((), {}, True)


def _own(intent: str, price: int) -> BookOrder:
    return BookOrder(IntentId(intent), "0.0.1", "BUY_YES", Micros(price), Shares(1_000_000), Shares(0), Shares(1_000_000), None)


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> agent_mod.Agent:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    # Q-10-5: the first Reprice place now goes through the veto review and the re-check; these tests are about the
    # Reprice bookkeeping, so the review proceeds and the re-check passes the Decision through (as test_tick does)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr("mercatrix.review.recheck", lambda d, *a, **k: d)
    ag.startup()
    assert isinstance(ag.ledger, OrderLedger)
    return ag


def _spy_halts(ag: agent_mod.Agent, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    halts: list[tuple[str, str]] = []
    real = ag.risk.halt

    def halt(cause: CauseTag, detail: str) -> StateChange:
        halts.append((cause, detail))
        return real(cause, detail)

    monkeypatch.setattr(ag.risk, "halt", halt)
    return halts


# --- R18 (Q-02-1) -----------------------------------------------------------------------------


def test_halt_cause_rank(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Two problems in one tick (an id conflict listed first, then cancel_not_working) -> one HALT with the
    higher-ranked cause; both problems in the detail."""
    ag = _agent(tmp_path, monkeypatch)
    led = ag.ledger
    led.before_send(IntentId("i-a"), WALKING_MARKET, "BUY_YES", Micros(400_000), Shares(1_000_000), Prob(0.5), _t(-300))
    led.before_send(IntentId("i-z"), WALKING_MARKET, "BUY_YES", Micros(410_000), Shares(1_000_000), Prob(0.5), _t(-300))
    led.before_cancel(IntentId("i-z"), _t(-300))
    for s in (-240, -180, -120):
        assert led.on_resend(IntentId("i-z"), _t(s)) is False
    halts = _spy_halts(ag, monkeypatch)
    ag.read = OneBookRead((_own("i-a", 450_000), _own("i-z", 410_000)))  # type: ignore[assignment]
    ag.tick(NOW)
    assert [c for c, _ in halts] == ["cancel_not_working"]
    assert "i-a" in halts[0][1] and "i-z" in halts[0][1]
    assert "reconcile_mismatch: " in halts[0][1] and "cancel_not_working: " in halts[0][1]


def test_halt_cause_rank_order() -> None:
    assert halt_cause([("reconcile_mismatch", "a"), ("unknown_submit", "b"), ("cancel_not_working", "c")]) \
        == "unknown_submit"
    assert halt_cause([("reconcile_mismatch", "a"), ("cancel_not_working", "c")]) == "cancel_not_working"
    assert halt_cause([("reconcile_mismatch", "a")]) == "reconcile_mismatch"


# --- R23 (Q-02-4) -----------------------------------------------------------------------------


def _make_ready(led: OrderLedger) -> None:
    """A two-sided Reprice on the walking market whose cancels are done: the market is `ready`, tag i-ask."""
    led.before_send(IntentId("i-bid"), WALKING_MARKET, "BUY_YES", Micros(400_000), Shares(1_000_000), Prob(0.5), _t(-100))
    led.before_send(IntentId("i-ask"), WALKING_MARKET, "BUY_NO", Micros(500_000), Shares(1_000_000), Prob(0.5), _t(-100))
    for i in ("i-bid", "i-ask"):
        led.before_cancel(IntentId(i), _t(-90), TAG)
    for s in (-80, -70):
        led.reconcile({WALKING_MARKET: Book(WALKING_MARKET, (), _t(s))}, Portfolio((), {}, True), _t(s))
    assert led.view().repricing == {WALKING_MARKET: ("ready", TAG)}


class RepricePlace:
    """decide(): at `ready`, the REPRICE place phase with the tag as rid."""

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        assert (v.repricing, v.reprice_id) == ("ready", TAG)
        return [Decision(v.market.market, DecisionKind.REPRICE, "reprice", "F moved", None, None, Prob(0.45),
                         Prob(0.05), Prob(0.02), QuotePair(bid=Micros(420_000), ask=Micros(480_000), size=Usd(1.0)),
                         None, reprice_id=v.reprice_id, reprice_phase="place")]


def _spy_finished(ag: agent_mod.Agent, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    seen: list[tuple[str, str, str]] = []
    real = ag.ledger.reprice_finished

    def spy(market: MarketId, rid: IntentId, outcome: Any, now: datetime) -> None:
        seen.append((market, rid, outcome))
        real(market, rid, outcome, now)

    monkeypatch.setattr(ag.ledger, "reprice_finished", spy)
    return seen


class FakeEx:
    """Stands in for the executor (ticket 3). Sends nothing to the ledger, so only the agent can clear tags."""

    def __init__(self, result: list[SubmitResult] | Exception) -> None:
        self.result = result

    def apply(self, d: Decision) -> list[SubmitResult]:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def resend_cancels(self, intents: Sequence[IntentId]) -> None:
        return None

    def as_sent(self, d: Decision) -> Decision:  # ticket 3 executor API: the Decision as it went out
        return d

    def take_halts(self) -> list[tuple[str, str]]:  # ticket 3 executor API: HALTs asked by the executor
        return []


def test_ready_gate_drop_clears_same_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag = _agent(tmp_path, monkeypatch)
    _make_ready(ag.ledger)
    ag.strategy = RepricePlace()
    ag.risk = DropAll(ag.policy, ag.store)  # a gate that drops every new-order Decision
    seen = _spy_finished(ag, monkeypatch)
    ag.tick(NOW)
    assert seen == [(WALKING_MARKET, TAG, "gate_drop")]
    assert ag.ledger.view().repricing == {}


def test_ready_hold_clears_same_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag = _agent(tmp_path, monkeypatch)
    _make_ready(ag.ledger)
    ag.strategy = HoldAll()  # a fixed Hold at `ready`
    seen = _spy_finished(ag, monkeypatch)
    ag.tick(NOW)
    assert seen == [(WALKING_MARKET, TAG, "hold")]
    assert ag.ledger.view().repricing == {}


class HaltedGate(ApproveAll):
    def state(self) -> tuple[TradingState, CauseTag | None]:
        return TradingState.HALTED, "operator_stop"


def test_ready_stop_between_legs_clears(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """The bid leg is sent, then a stop holds the ask (R40): outcome `stopped`, tags gone the same tick."""
    ag = _agent(tmp_path, monkeypatch)
    _make_ready(ag.ledger)
    ag.strategy = RepricePlace()
    ag.risk = HaltedGate(ag.policy, ag.store)
    ag.ex = FakeEx([SubmitResult(IntentId("i-new-bid"), None, "ACCEPTED")])  # type: ignore[assignment]
    seen = _spy_finished(ag, monkeypatch)
    ag.tick(NOW)
    assert seen == [(WALKING_MARKET, TAG, "stopped")]
    assert ag.ledger.view().repricing == {}


@pytest.mark.parametrize(
    ("results", "outcome"),
    [
        ([SubmitResult(IntentId("b"), None, "ACCEPTED"), SubmitResult(IntentId("a"), None, "UNKNOWN")], "placed"),
        ([SubmitResult(IntentId("b"), None, "ACCEPTED")], "partial"),
        ([], "would_cross"),
        ([SubmitResult(IntentId("b"), None, "REJECTED")], "error"),
    ],
)
def test_ready_place_outcomes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None,
                              results: list[SubmitResult], outcome: str) -> None:
    ag = _agent(tmp_path, monkeypatch)
    _make_ready(ag.ledger)
    ag.strategy = RepricePlace()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.ex = FakeEx(results)  # type: ignore[assignment]
    seen = _spy_finished(ag, monkeypatch)
    ag.tick(NOW)
    assert seen == [(WALKING_MARKET, TAG, outcome)]
    assert ag.ledger.view().repricing == {}


def test_ready_executor_raises_never_ready_next_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      no_network: None) -> None:
    ag = _agent(tmp_path, monkeypatch)
    _make_ready(ag.ledger)
    ag.strategy = RepricePlace()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.ex = FakeEx(RuntimeError("send blew up"))  # type: ignore[assignment]
    seen = _spy_finished(ag, monkeypatch)
    with pytest.raises(RuntimeError, match="send blew up"):
        ag.tick(NOW)
    assert seen == [(WALKING_MARKET, TAG, "error")]
    assert ag.ledger.view().repricing == {}  # the next tick's view() cannot read `ready`


class FailedPortfolioRead(OneBookRead):
    """The book read works (empty), the portfolio read fails (read_ok=False)."""

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return Portfolio((), {}, False)


def test_tick_failed_portfolio_read_is_not_a_miss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  no_network: None) -> None:
    """R22 at tick level: with read_ok=False the tick skips reconcile, so an order the book no longer shows is not
    missed (no CANCELED, no HALT), however many ticks pass."""
    ag = _agent(tmp_path, monkeypatch)
    led = ag.ledger
    led.reconcile({}, Portfolio((), {}, True), _t(-100))
    led.before_send(IntentId("i-c"), WALKING_MARKET, "BUY_YES", Micros(400_000), Shares(1_000_000), Prob(0.5),
                    _t(-100))
    led.before_cancel(IntentId("i-c"), _t(-90))
    halts = _spy_halts(ag, monkeypatch)
    ag.read = FailedPortfolioRead(())  # type: ignore[assignment]
    # Ticket 3: the real executor resends the due cancel; the venue double accepts it (an API REJECTED would
    # reopen the order, R15, which is not what this test is about).
    monkeypatch.setattr(ag.ex.orders, "cancel", lambda i, m=None: SubmitResult(i, None, "ACCEPTED"))
    for s in (0, 10, 20):
        ag.read.at = _t(s)  # type: ignore[attr-defined]
        ag.tick(_t(s))
    o = led.order(IntentId("i-c"))
    assert (o.state, o.missed_reads) == (OrderState.PENDING_CANCEL, 0)
    assert halts == []


def test_known_intent_halts_through_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R16: a known intent id is refused (never sent) and the next Agent.tick halts the RiskGate once, cause
    reconcile_mismatch, with the id in the detail."""
    from mercatrix.ledger import IntentReused, PlaceRefused

    ag = _agent(tmp_path, monkeypatch)
    led = ag.ledger
    led.reconcile({}, Portfolio((), {}, True), _t(-100))
    led.before_send(IntentId("dup-1"), WALKING_MARKET, "BUY_YES", Micros(400_000), Shares(1_000_000), Prob(0.5),
                    _t(-100))
    led.on_submit(IntentId("dup-1"), SubmitResult(IntentId("dup-1"), None, "REJECTED"), _t(-100))  # FAILED
    with pytest.raises(PlaceRefused) as err:
        led.before_send(IntentId("dup-1"), WALKING_MARKET, "BUY_YES", Micros(400_000), Shares(1_000_000),
                        Prob(0.5), _t(-50))
    assert isinstance(err.value, IntentReused)
    assert [e.data["intent"] for e in ag.store.events("order_create_pending")] == ["dup-1"]
    halts = _spy_halts(ag, monkeypatch)
    ag.read = OneBookRead(())  # type: ignore[assignment]
    ag.tick(NOW)
    assert [c for c, _ in halts] == ["reconcile_mismatch"] and "dup-1" in halts[0][1]
    ag.read.at = _t(10)  # type: ignore[attr-defined]
    ag.tick(_t(10))
    assert len(halts) == 1  # reported once
