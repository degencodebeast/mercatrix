"""Ticket 4a through the agent: requests (R104), stop (R39, R40), shutdown (R42), state records (R34), the stale
rules through the real FeedHub (R30), the executor's cancel paths (F1, F2) and the no-F rule (09 item 1).
PAPER: FakePrism behind the real clients; feeds over the recorded transport."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_tick import NOW, Proceed, _records, _rt
from venue_fakes import clients, fake_with_market, paper_order_fakes
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import pricer as pricer_mod
from mercatrix import review as review_mod
from mercatrix.domain import (
    Decision,
    DecisionKind,
    IntentId,
    MarketView,
    Micros,
    OrderState,
    PreflightCheck,
    PreflightReport,
    Prob,
    QuotePair,
    TradingState,
    Usd,
)
from mercatrix.executor import Executor, make_executor
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore, StoreEvent
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_read import MarketCache
from mercatrix.walking_path import WALKING_MARKET

PASS = PreflightReport((PreflightCheck("all", "PASS", ""),), True)


class Quote4060:
    """Quotes the walking market bid 40c, ask 60c, USD 1 a side (both rest on the empty walking book)."""

    def __init__(self) -> None:
        self.views: list[MarketView] = []

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        self.views.append(v)
        if any(o.state in (OrderState.OPEN, OrderState.PENDING_CANCEL) for o in v.own):
            return [Decision(v.market.market, DecisionKind.HOLD, "resting", "quote rests", None, None, None, None,
                             None, None, None)]
        return [Decision(v.market.market, DecisionKind.QUOTE, "quote", "F 50c", None, None, Prob(0.5), Prob(0.05),
                         Prob(0.02), QuotePair(Micros(400_000), Micros(600_000), Usd(1.0)), None)]


class FakeClock:
    """The executor's clock and sleep: time moves only when the sweep waits."""

    def __init__(self) -> None:
        self.t = NOW

    def now(self) -> datetime:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += timedelta(seconds=s)


@pytest.fixture
def paper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> Iterator[tuple[Any, FakePrism]]:
    """A built PAPER agent over a FakePrism this test can see; Proceed review, pass-through recheck."""
    use_recorded_feeds(monkeypatch)
    made = paper_order_fakes(monkeypatch)  # PAPER (Q-06-2): walking-path reads, our orders on make_venue's FakePrism
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    fake = made[-1]
    clock = FakeClock()
    ag.ex.clock, ag.ex.sleep = clock.now, clock.sleep
    ag.strategy = Quote4060()
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    ag.startup()
    yield ag, fake


def _stop_request(ag: Any, rid: str, at: datetime, source: str = "cli") -> None:
    ag.store.append(StoreEvent("stop_request", at, {"request_id": rid, "source": source, "reason": "operator"}))


def _state_records(tmp_path: Path) -> list[dict[str, Any]]:
    return [r for r in _records(tmp_path) if r["k"] == "state"]


# --- R34 -------------------------------------------------------------------------------------------------------


def test_state_record(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    """A Trading state change appends a `state_change` Store event and writes a `state` record (fr, to, cz, who);
    never a pull or hold record."""
    ag, _ = paper
    _stop_request(ag, "s-1", NOW, source="web")
    ag.tick(NOW)
    (rec,) = _state_records(tmp_path)
    assert (rec["fr"], rec["to"], rec["cz"], rec["who"]) == ("ACTIVE", "HALTED", "stop_endpoint", "stop-endpoint")
    (ev,) = ag.store.events("state_change")
    assert (ev.data["fr"], ev.data["to"], ev.data["cz"], ev.data["who"]) == (
        "ACTIVE", "HALTED", "stop_endpoint", "stop-endpoint")
    assert not any(r["k"] in ("pull", "hold") and "stop" in r.get("code", "") for r in _records(tmp_path))


def test_status_shows_breaker_and_pulled(paper: tuple[Any, FakePrism]) -> None:
    ag, _ = paper
    ag.risk.trip("stale_reference", "x", NOW)
    ag.tick(NOW)
    data = list(ag.store.events("status"))[-1].data
    assert data["breaker_trips"] == 1 and data["trading_state"] == "ACTIVE"


# --- R104 requests ---------------------------------------------------------------------------------------------


def test_request_applied_once(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, _ = paper
    _stop_request(ag, "s-1", NOW)
    ag.tick(NOW)
    ag.tick(NOW + timedelta(seconds=10))
    applied = list(ag.store.events("request_applied"))
    assert [(e.data["request_id"], e.data["result"]) for e in applied] == [("s-1", "applied")]
    assert len(_state_records(tmp_path)) == 1
    # a restart reads the same Store: nothing is applied twice
    again = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    assert again.apply_requests(NOW + timedelta(seconds=20)) == []
    assert len(list(again.store.events("request_applied"))) == 1


def test_stop_request_while_halted_no_second_stop(paper: tuple[Any, FakePrism], tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    ag, _ = paper
    ag.risk.halt("reconcile_mismatch", "x", now=NOW)
    calls: list[object] = []
    monkeypatch.setattr(ag, "stop", lambda *a, **k: calls.append(a))
    _stop_request(ag, "s-1", NOW)
    ag.tick(NOW)
    assert calls == []
    (e,) = ag.store.events("request_applied")
    assert e.data["result"].startswith("already HALTED")
    assert ag.risk.state() == (TradingState.HALTED, "reconcile_mismatch")
    assert _state_records(tmp_path) == []


def test_rearm_older_than_stop_refused(paper: tuple[Any, FakePrism]) -> None:
    """rearm t=100, stop t=102: the stop applies, the older rearm is applied and refused, state stays HALTED."""
    ag, _ = paper
    ag.preflight = lambda: PASS
    t100 = NOW + timedelta(seconds=100)
    ag.store.append(StoreEvent("rearm_request", t100, {"request_id": "r-1", "ack": "yes"}))
    _stop_request(ag, "s-1", t100 + timedelta(seconds=2))
    ag.tick(t100 + timedelta(seconds=3))
    res = {e.data["request_id"]: e.data["result"] for e in ag.store.events("request_applied")}
    assert res["s-1"] == "applied"
    assert res["r-1"].startswith("refused: older than a stop")
    assert ag.risk.state()[0] == TradingState.HALTED
    assert list(ag.store.events("rearm")) == []


@pytest.mark.parametrize("stop_at, rearm_at", [(50, 0), (0, 0), (0, 50)])
def test_requests_applied_in_store_seq(paper: tuple[Any, FakePrism], stop_at: int, rearm_at: int) -> None:
    """R104 (Q-04a-1 B): across kinds requests apply in Store sequence, never by `at`. The stop is written first:
    with a later, the same or an earlier `at` than the rearm it is applied first, and the rearm after it counts."""
    ag, _ = paper
    ag.preflight = lambda: PASS
    _stop_request(ag, "s-1", NOW + timedelta(seconds=stop_at))  # seq n
    ag.store.append(StoreEvent("rearm_request", NOW + timedelta(seconds=rearm_at),
                               {"request_id": "r-1", "ack": "ok"}))  # seq n+1
    ag.tick(NOW + timedelta(seconds=60))
    res = [(e.data["request_id"], e.data["result"]) for e in ag.store.events("request_applied")]
    assert res == [("s-1", "applied"), ("r-1", "applied")]
    assert ag.risk.state() == (TradingState.ACTIVE, "rearm")


@pytest.mark.parametrize("rearm_at, stop_at", [(50, 0), (0, 0), (0, 50)])
def test_rearm_written_before_stop_refused(paper: tuple[Any, FakePrism], rearm_at: int, stop_at: int) -> None:
    """R104 by seq: a rearm written before a stop is refused whatever the two `at` values say; state stays HALTED."""
    ag, _ = paper
    ag.preflight = lambda: PASS
    ag.store.append(StoreEvent("rearm_request", NOW + timedelta(seconds=rearm_at), {"request_id": "r-1"}))
    _stop_request(ag, "s-1", NOW + timedelta(seconds=stop_at))
    ag.tick(NOW + timedelta(seconds=60))
    res = {e.data["request_id"]: e.data["result"] for e in ag.store.events("request_applied")}
    assert res["s-1"] == "applied" and res["r-1"].startswith("refused: older than a stop")
    assert ag.risk.state() == (TradingState.HALTED, "operator_stop")


def test_rearm_after_stop_rearms(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, fake = paper
    ag.preflight = lambda: PASS
    _stop_request(ag, "s-1", NOW)
    ag.tick(NOW)
    assert fake.resting() == []
    ag.store.append(StoreEvent("rearm_request", NOW + timedelta(seconds=5), {"request_id": "r-1", "ack": "ok"}))
    ag.tick(NOW + timedelta(seconds=10))
    assert ag.risk.state() == (TradingState.ACTIVE, "rearm")
    assert [r["cz"] for r in _state_records(tmp_path)] == ["operator_stop", "rearm"]
    assert not ag.ex.stop_requested()  # the stop is older than the applied rearm (R40)


def test_rearm_refused_by_preflight_stub(paper: tuple[Any, FakePrism]) -> None:
    """Until ticket 4b the preflight stub fails: a rearm request is applied and refused."""
    ag, _ = paper
    ag.risk.halt("operator_stop", "x", now=NOW)
    ag.store.append(StoreEvent("rearm_request", NOW, {"request_id": "r-1"}))
    ag.tick(NOW)
    (e,) = ag.store.events("request_applied")
    assert e.data["result"].startswith("refused: preflight failed")
    assert ag.risk.state()[0] == TradingState.HALTED


def test_effect_and_applied_atomic(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    """A crash between the effect and its request_applied (injected inside the one transaction) writes neither;
    the next tick applies the request once."""
    ag, _ = paper
    _stop_request(ag, "s-1", NOW)
    real = ag.store.append_many

    def crash_mid(es: list[StoreEvent]) -> None:
        if any(e.kind == "request_applied" for e in es):
            es = [e if e.kind != "request_applied" else StoreEvent("crash", e.at, {})  # type: ignore[arg-type]
                  for e in es]
        real(es)

    monkeypatch.setattr(ag.store, "append_many", crash_mid)
    with pytest.raises(ValueError, match="unknown Store event kind"):
        ag.tick(NOW)
    assert list(ag.store.events("state_change")) == []
    assert list(ag.store.events("request_applied")) == []
    assert ag.risk.state()[0] == TradingState.ACTIVE
    monkeypatch.setattr(ag.store, "append_many", real)
    ag.tick(NOW + timedelta(seconds=10))
    assert len(list(ag.store.events("state_change"))) == 1
    assert len(list(ag.store.events("request_applied"))) == 1


# --- R39, R40 stop -------------------------------------------------------------------------------------------


def test_stop_blocks_then_sweeps(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    """HALTED is in the Store before the first cancel reaches the venue; the sweep leaves zero own resting; the
    Decisions of the same tick are held, never sent."""
    ag, fake = paper
    ag.tick(NOW)
    assert len(fake.resting()) == 2
    halted_at_cancel: list[bool] = []
    real_call = fake.__class__.__call__

    def spy(self: FakePrism, req: httpx.Request) -> httpx.Response:
        if "Cancel" in req.url.path:
            halted_at_cancel.append(any(e.data["to"] == "HALTED" for e in ag.store.events("state_change")))
        return real_call(self, req)

    monkeypatch.setattr(FakePrism, "__call__", spy)
    _stop_request(ag, "s-1", NOW + timedelta(seconds=5))
    ag.strategy = Quote4060()  # would quote again if anything got through
    places = len(fake.places)
    out = ag.tick(NOW + timedelta(seconds=10))
    assert halted_at_cancel and all(halted_at_cancel)
    assert fake.resting() == []
    assert len(fake.places) == places
    assert all(d.kind != DecisionKind.QUOTE for d in out)


def test_hcs_timeout_never_delays_sweep(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    """The `state` record hangs on its HCS write: the sweep's cancels go out while it still hangs."""
    ag, fake = paper
    ag.tick(NOW)
    release = threading.Event()
    hung_at_cancel: list[bool] = []
    real_submit = ag.log.submit

    def slow_submit(raw: bytes, timeout_s: float) -> object:
        if json.loads(raw).get("k") == "state":
            release.wait(5)
        return real_submit(raw, timeout_s)

    real_call = fake.__class__.__call__

    def spy(self: FakePrism, req: httpx.Request) -> httpx.Response:
        if "Cancel" in req.url.path:
            hung_at_cancel.append(not release.is_set())
        return real_call(self, req)

    monkeypatch.setattr(ag.log, "submit", slow_submit)
    monkeypatch.setattr(FakePrism, "__call__", spy)
    _stop_request(ag, "s-1", NOW)
    try:
        ag.apply_requests(NOW + timedelta(seconds=10))
    finally:
        release.set()
    assert hung_at_cancel and all(hung_at_cancel)
    assert fake.resting() == []


def test_stop_drains_take_halts(paper: tuple[Any, FakePrism]) -> None:
    """Gate 03 F2: a HALT the executor queued is drained by stop() in the same tick (no halt_pending gap)."""
    ag, _ = paper
    ag.ex._halts.append(("reconcile_mismatch", "queued by a leg error"))
    ag.stop("operator_stop", "test", "operator-cli", NOW)
    assert ag.ex.take_halts() == []
    assert ag.risk.state() == (TradingState.HALTED, "operator_stop")


def test_stop_checked_before_each_send(tmp_path: Path, no_network: None) -> None:
    """R40: a stop_request written between the two legs of a pair blocks the second leg; the first leg is cancelled
    (R13: it never rests alone)."""
    fake = fake_with_market()
    read, orders = clients(fake)
    p = Policy(mode="PAPER")
    store = SqliteStore(str(tmp_path / "s.db"))
    ledger = OrderLedger(p, store)
    ex = make_executor(p, orders, MarketCache(read, p.metadata_refresh), ledger, store)
    real_place = orders.place

    def place_then_stop(*a: Any, **k: Any) -> Any:
        r = real_place(*a, **k)
        store.append(StoreEvent("stop_request", NOW, {"request_id": "s-1", "source": "web"}))
        return r

    orders.place = place_then_stop  # type: ignore[method-assign]
    m = fake.markets[0].market
    d = Decision(m, DecisionKind.QUOTE, "quote", "F 50c", None, None, Prob(0.5), Prob(0.05), Prob(0.02),
                 QuotePair(Micros(400_000), Micros(600_000), Usd(1.0)), None)
    ex.apply(d)
    assert len(fake.places) == 1
    assert fake.resting() == []  # the first leg was cancelled
    assert ex.as_sent(d).code == "stop_requested"


def test_stop_request_after_rearm_only(paper: tuple[Any, FakePrism]) -> None:
    """Only a stop_request newer than the latest applied rearm counts: an older one is marked applied with no
    effect and blocks no send; a newer one stops."""
    ag, fake = paper
    _stop_request(ag, "old", NOW + timedelta(seconds=9))  # Store order counts, not `at` (Q-04a-1 B)
    ag.store.append(StoreEvent("rearm", NOW, {"ack": "x", "epoch": 1}))
    assert not ag.ex.stop_requested()
    ag.tick(NOW + timedelta(seconds=10))
    assert ag.risk.state()[0] == TradingState.ACTIVE
    assert len(fake.resting()) == 2  # the quote went out
    (e,) = ag.store.events("request_applied")
    assert e.data["result"].startswith("ignored")
    _stop_request(ag, "new", NOW + timedelta(seconds=15))
    assert ag.ex.stop_requested()
    ag.tick(NOW + timedelta(seconds=20))
    assert ag.risk.state() == (TradingState.HALTED, "operator_stop")
    assert fake.resting() == []


# --- R42 shutdown -----------------------------------------------------------------------------------------------


def test_shutdown_sweeps_or_records(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, fake = paper
    ag.tick(NOW)
    assert len(fake.resting()) == 2
    ag.shutdown(True, "shutdown")
    assert fake.resting() == []
    assert [(r["cz"], r["to"]) for r in _state_records(tmp_path)] == [("shutdown", "HALTED")]
    assert list(ag.store.events("leave_orders")) == []


def test_shutdown_records_what_it_cannot_sweep(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, fake = paper
    ag.tick(NOW)
    stuck = fake.resting()[0].intent
    fake.never_remove.add(str(stuck))
    ag.shutdown(True, "shutdown")
    (ev,) = ag.store.events("leave_orders")
    assert ev.data["intents"] == [stuck]
    assert [r["cz"] for r in _state_records(tmp_path)] == ["shutdown", "leave_orders"]
    assert stuck in _state_records(tmp_path)[-1]["why"]


def test_shutdown_without_sweep_leaves_orders(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, fake = paper
    ag.tick(NOW)
    ids = sorted(str(o.intent) for o in fake.resting())
    cancels = len(fake.cancels)
    ag.shutdown(False, "operator chose leave")
    assert len(fake.cancels) == cancels and len(fake.resting()) == 2
    (ev,) = ag.store.events("leave_orders")
    assert ev.data["intents"] == ids
    (rec,) = _state_records(tmp_path)
    assert rec["cz"] == "leave_orders" and all(i in rec["why"] for i in ids)


def test_restart_after_shutdown_not_halted(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, _ = paper
    ag.shutdown(True, "shutdown")
    again = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    assert again.risk.state() == (TradingState.ACTIVE, None)


# --- R30 through the real FeedHub -----------------------------------------------------------------------------


def test_unchanged_prism_book_not_stale(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    """The Prism book is not a feed: the same book for 15 ticks (150 s) never Pulls while the references are fresh."""
    ag, _ = paper
    monkeypatch.setattr(ag.feeds, "is_stale", lambda *a, **k: False)
    kinds = [d.kind for i in range(15) for d in ag.tick(NOW + timedelta(seconds=10 * i))]
    assert DecisionKind.PULL not in kinds
    assert ag.risk.stale_markets() == frozenset()


def test_frozen_venue_ts_pulls(paper: tuple[Any, FakePrism]) -> None:
    """The recorded Deribit quote never moves its venue time: past the Deribit window (120 s) the walking market is
    Pulled, the reason names the reference and its time source, and the state stays ACTIVE."""
    ag, fake = paper
    t0 = NOW  # the recorded feeds read at the fixed FEED_NOW (= NOW)
    ag.tick(t0)
    assert len(fake.resting()) == 2
    out = ag.tick(t0 + timedelta(seconds=130))
    (d,) = [d for d in out if d.market == WALKING_MARKET]
    assert (d.kind, d.code) == (DecisionKind.PULL, "stale_reference")
    assert "deribit" in d.reason and "venue time" in d.reason
    assert fake.resting() == []
    assert ag.risk.state()[0] == TradingState.ACTIVE


def test_strategy_never_pulls(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    """R29: over fresh, stale and resumed ticks with the real strategy, decide() never returns a Pull; every Pull of
    the tick comes from the gate."""
    from mercatrix import strategy as strategy_mod

    ag, _ = paper
    real = strategy_mod.make_strategy(ag.policy)
    decided: list[Decision] = []

    class Spy:
        def decide(self, v: MarketView, p: Policy) -> list[Decision]:
            out = real.decide(v, p)
            decided.extend(out)
            return out

    ag.strategy = Spy()
    stale = {"on": False}
    monkeypatch.setattr(ag.feeds, "is_stale", lambda *a, **k: stale["on"])
    pulls = 0
    for i in range(8):
        stale["on"] = i in (2, 3)
        pulls += sum(d.kind == DecisionKind.PULL for d in ag.tick(NOW + timedelta(seconds=10 * i)))
    assert pulls == 1
    assert all(d.kind != DecisionKind.PULL for d in decided)


# --- F1, F2 executor cancel paths -----------------------------------------------------------------------------


def _ex(tmp_path: Path) -> tuple[Executor, OrderLedger, FakePrism]:
    fake = fake_with_market()
    read, orders = clients(fake)
    p = Policy(mode="PAPER")
    store = SqliteStore(str(tmp_path / "s.db"))
    ledger = OrderLedger(p, store)
    return make_executor(p, orders, MarketCache(read, p.metadata_refresh), ledger, store), ledger, fake


def _cancel_carrier(m: Any, kind: DecisionKind, tag: str | None) -> Decision:
    return Decision(m, kind, "no_usable_reference" if kind == DecisionKind.REFUSE else "live_order_cancel",
                    "cancelled bid 40c", None, None, None, None, None, None, None,
                    IntentId(tag) if tag else None, "cancel")


@pytest.mark.parametrize("kind", [DecisionKind.REFUSE, DecisionKind.HOLD])
def test_refuse_or_hold_with_cancels_reaches_venue(tmp_path: Path, no_network: None, kind: DecisionKind) -> None:
    """F1: the executor acts on a Refuse or Hold that carries reprice_phase cancel: its cancels reach FakePrism."""
    ex, ledger, fake = _ex(tmp_path)
    m = fake.markets[0].market
    q = Decision(m, DecisionKind.QUOTE, "quote", "F 50c", None, None, Prob(0.5), Prob(0.05), Prob(0.02),
                 QuotePair(Micros(400_000), Micros(600_000), Usd(1.0)), None)
    placed = [r.intent for r in ex.apply(q)]
    assert len(fake.resting()) == 2
    ex.apply(_cancel_carrier(m, kind, min(i for i in placed if i)))
    assert fake.resting() == []
    assert {ledger.order(i).state for i in placed if i} == {OrderState.PENDING_CANCEL}


def test_two_reprice_tags_one_cancel(tmp_path: Path, no_network: None) -> None:
    """F2: an order already PENDING_CANCEL under one tag gets no second cancel when the exit step adds another tag
    (R134 b); the open order beside it is cancelled once; the market stays cancel_pending (R23)."""
    ex, ledger, fake = _ex(tmp_path)
    m = fake.markets[0].market
    q = Decision(m, DecisionKind.QUOTE, "quote", "F 50c", None, None, Prob(0.5), Prob(0.05), Prob(0.02),
                 QuotePair(Micros(400_000), Micros(600_000), Usd(1.0)), None)
    a, b = (r.intent for r in ex.apply(q))
    assert a is not None and b is not None
    first = Decision(m, DecisionKind.REPRICE, "reprice_cancel", "F moved", None, None, None, None, None, None, None,
                     a, "cancel")
    ex._cancel([a], a)  # the first tag: only order a is cancelled
    assert ledger.order(a).state == OrderState.PENDING_CANCEL and ledger.order(a).reprice_tag == a
    sent = len(fake.cancels)
    ex.apply(_cancel_carrier(m, DecisionKind.HOLD, b))  # the second tag
    assert len(fake.cancels) == sent + 1  # b only; a got no second cancel
    assert fake.cancels.count(a) == 1 and fake.cancels.count(b) == 1
    assert ledger.order(a).reprice_tag == a
    assert ledger.view().repricing[m][0] == "cancel_pending"
    assert first.reprice_phase == "cancel"


# --- 09 item 1: no finite F this tick -> decide() never sees PriceBook.latest ------------------------------------


def test_no_f_this_tick_never_reuses_latest(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    ag, _ = paper
    real = pricer_mod.fair_price
    calls = {"n": 0}

    def second_tick_none(*a: Any, **k: Any) -> Any:
        calls["n"] += 1
        return real(*a, **k) if calls["n"] == 1 else None

    monkeypatch.setattr(pricer_mod, "fair_price", second_tick_none)
    ag.tick(NOW)
    assert ag.strategy.views[-1].fair is not None
    ag.tick(NOW + timedelta(seconds=10))
    assert ag.prices.latest(WALKING_MARKET) is not None  # kept for loss marking (R96)
    assert ag.strategy.views[-1].fair is None


# --- after 09: the real strategy and pricer through the tick ---------------------------------------------------


def _real_strategy(ag: Any) -> None:
    from mercatrix import strategy as strategy_mod

    ag.strategy = strategy_mod.make_strategy(ag.policy)


def _quote_feed(ag: Any, monkeypatch: pytest.MonkeyPatch, prob: dict[str, float | None]) -> None:
    """The walking reference answers its recorded quote with yes_prob = prob["p"] (50c: both sides inside the band)."""
    import dataclasses

    real_latest = ag.feeds.latest

    def latest(key: Any) -> Any:
        q = real_latest(key)
        return q if q is None else dataclasses.replace(q, yes_prob=0.5 if prob["p"] is None else prob["p"])

    monkeypatch.setattr(ag.feeds, "latest", latest)


def _walking(out: list[Decision]) -> list[Decision]:
    return [d for d in out if d.market == WALKING_MARKET]


@pytest.mark.parametrize("bad", [float("nan"), 1.5, -0.1])
def test_no_finite_f_refuses_and_never_quotes_from_latest(paper: tuple[Any, FakePrism],
                                                           monkeypatch: pytest.MonkeyPatch, bad: float) -> None:
    """09 item 1 and gate-09 M1: a tick whose reference gives no finite F in [0, 1] (NaN, 1.5, -0.1) gets Refuse
    no_usable_reference with no quote, and cancels the resting quote; PriceBook.latest keeps the last F for loss
    marking only."""
    ag, fake = paper
    _real_strategy(ag)
    prob: dict[str, float | None] = {"p": None}
    _quote_feed(ag, monkeypatch, prob)
    first = _walking(ag.tick(NOW))
    assert [d.kind for d in first] == [DecisionKind.QUOTE]
    assert len(fake.resting()) == 2
    last_f = ag.prices.latest(WALKING_MARKET)
    prob["p"] = bad
    (d,) = _walking(ag.tick(NOW + timedelta(seconds=10)))
    assert (d.kind, d.code, d.quote) == (DecisionKind.REFUSE, "no_usable_reference", None)
    assert d.reprice_phase == "cancel"  # R134: the Refuse carries the cancel of both resting legs
    assert fake.resting() == []
    assert ag.prices.latest(WALKING_MARKET) == last_f
    assert ag.strategy is not None and ag.risk.side_resume(WALKING_MARKET) == {"BUY_YES": 0, "BUY_NO": 0}


def test_flapping_fair_no_churn_with_orders(paper: tuple[Any, FakePrism], monkeypatch: pytest.MonkeyPatch) -> None:
    """R134(a) with a pass-through review (so orders really rest): F on, off, on, off, on: one cancel, then no
    requote while the fair price flaps; with F steady for 3 ticks the market quotes again."""
    ag, fake = paper
    _real_strategy(ag)
    prob: dict[str, float | None] = {"p": None}
    _quote_feed(ag, monkeypatch, prob)
    seen: list[Decision] = []
    for i, p in enumerate([None, float("nan"), None, float("nan"), None]):
        prob["p"] = p
        seen += _walking(ag.tick(NOW + timedelta(seconds=10 * i)))
    assert seen[0].kind == DecisionKind.QUOTE
    assert sum(d.reprice_phase == "cancel" for d in seen) == 1
    assert all(d.kind != DecisionKind.QUOTE for d in seen[1:])
    places = len(fake.places)
    codes = [_walking(ag.tick(NOW + timedelta(seconds=10 * i)))[-1].code for i in range(5, 9)]
    assert codes[:2] == ["resume_wait", "resume_wait"] and "quote" in codes[2:]
    assert len(fake.places) > places


def test_cancel_not_working_counts_as_breaker_trip(paper: tuple[Any, FakePrism], tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """R106 -> R36: a HALT cancel_not_working is also a breaker trip, counted across a restart (2 earlier trips +
    this one = 3)."""
    ag, _ = paper
    ag.risk.trip("stale_reference", "one", NOW)
    ag.risk.trip("stale_reference", "two", NOW)
    again = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))  # restart: the count comes back from the Store
    assert again.risk.breaker_trips() == 2
    monkeypatch.setattr(again.ledger, "reconcile", lambda *a, **k: [("cancel_not_working", "i-1: 3 resends")])
    again.tick(NOW + timedelta(seconds=10))
    assert again.risk.state() == (TradingState.HALTED, "cancel_not_working")
    trips = list(again.store.events("breaker_trip"))
    assert [t.data["cause"] for t in trips] == ["stale_reference", "stale_reference", "cancel_not_working"]
    assert agent_mod.build(_rt(tmp_path), Secrets(role="agent")).risk.breaker_trips() == 3


def test_cancel_not_working_third_trip_escalates_when_active(tmp_path: Path) -> None:
    """The trip itself: with 2 trips and the gate still ACTIVE, a cancel_not_working trip is the 3rd -> HALTED."""
    from mercatrix.risk import RiskGate

    g = RiskGate(Policy(mode="PAPER"), SqliteStore(str(tmp_path / "s.db")))
    g.trip("stale_reference", "1", NOW)
    g.trip("stale_reference", "2", NOW)
    c = g.trip("cancel_not_working", "3", NOW)
    assert c is not None and c.cause == "breaker_escalation"


# --- gate 4a round 1 -----------------------------------------------------------------------------------------------


def test_stop_during_rearm_not_lost(paper: tuple[Any, FakePrism]) -> None:
    """Gate 4a H1 (R104, R40): a /stop written while a rearm is applied (here: during preflight) is never lost. The
    rearm event records the seq of its rearm_request; the later stop counts, is applied right after the rearm, and
    the state ends HALTED with the stop check on."""
    ag, _ = paper
    _stop_request(ag, "s-1", NOW)
    ag.tick(NOW)
    ag.store.append(StoreEvent("rearm_request", NOW, {"request_id": "r-1", "ack": "ok"}))

    def preflight_then_stop() -> PreflightReport:
        _stop_request(ag, "s-2", NOW + timedelta(seconds=11), source="web")  # another process writes the stop
        return PASS

    ag.preflight = preflight_then_stop
    ag.tick(NOW + timedelta(seconds=10))
    assert ag.risk.state() == (TradingState.HALTED, "stop_endpoint")
    assert ag.ex.stop_requested()
    ag.tick(NOW + timedelta(seconds=20))
    res = {e.data["request_id"]: e.data["result"] for e in ag.store.events("request_applied")}
    assert res == {"s-1": "applied", "r-1": "applied", "s-2": "applied"}
    assert ag.risk.state()[0] == TradingState.HALTED and ag.ex.stop_requested()
    (rearm,) = ag.store.events("rearm")
    (r1,) = ag.store.events("rearm_request")
    assert rearm.data["req_seq"] == r1.seq


def test_restart_after_leave_orders_halted_with_cause(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    """Q-04a-3 B: a shutdown that leaves own orders restarts HALTED with cause orders_left_at_exit (never None);
    only a rearm with zero own resting leaves it."""
    ag, fake = paper
    ag.tick(NOW)
    fake.never_remove.add(str(fake.resting()[0].intent))
    ag.shutdown(True, "shutdown")
    again = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    assert again.risk.state() == (TradingState.HALTED, "orders_left_at_exit")
    from mercatrix.risk import RearmRefused

    with pytest.raises(RearmRefused):
        again.risk.rearm("ack", PASS, again.risk.loss_view(again.prices, NOW), 1, NOW)
    again.risk.rearm("ack", PASS, again.risk.loss_view(again.prices, NOW), 0, NOW)
    assert again.risk.state() == (TradingState.ACTIVE, "rearm")


def test_restart_after_leave_without_sweep_halted_with_cause(paper: tuple[Any, FakePrism], tmp_path: Path) -> None:
    ag, _ = paper
    ag.tick(NOW)
    ag.shutdown(False, "operator chose leave")
    assert agent_mod.build(_rt(tmp_path), Secrets(role="agent")).risk.state() == (
        TradingState.HALTED, "orders_left_at_exit")
