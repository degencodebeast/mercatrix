"""R109 tick order, R113 status rows, R91 end-to-end tick, R90 factory swap through Agent.tick, R102 no HCS."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import PAPER_POLICY
from identity_fakes import walking_dated_key
from veto_fakes import use_proceed_veto
from walking_feeds import use_recorded_feeds

import mercatrix.identity.check
from mercatrix import agent as agent_mod
from mercatrix import pricer as pricer_mod
from mercatrix import review as review_mod
from mercatrix import risk as risk_mod
from mercatrix.domain import (
    Book,
    BookOrder,
    Decision,
    DecisionKind,
    GateVerdict,
    IntentId,
    LedgerView,
    MarketId,
    MarketView,
    Micros,
    OrderState,
    OwnOrder,
    Portfolio,
    PrismMarket,
    Prob,
    QuotePair,
    ReviewResult,
    Shares,
    Usd,
)
from mercatrix.feeds.keys import record_ref
from mercatrix.hcslog import JsonlLog, read_paper_log
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.review import Reviewer
from mercatrix.risk import RiskGate
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue.chain import StubChain
from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
SEED = "0.0.10942344"


def _rt(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid",
        cors_origin=None,
    )


def _build(tmp_path: Path) -> agent_mod.Agent:
    return agent_mod.build(_rt(tmp_path), Secrets(role="agent"))


def _records(tmp_path: Path) -> list[dict[str, Any]]:
    return [r for _, rec in read_paper_log(str(tmp_path / "r.jsonl")) if (r := json.loads(rec))["k"] != "identity"]  # identity: ticket 5


class Spy:
    """Wraps an object; every method call appends `<name>.<method>` to the shared call list."""

    def __init__(self, name: str, target: object, calls: list[str]) -> None:
        self._name, self._target, self._calls = name, target, calls

    def __getattr__(self, attr: str) -> Any:
        v = getattr(self._target, attr)
        if not callable(v):
            return v

        def wrapped(*a: object, **k: object) -> object:
            self._calls.append(f"{self._name}.{attr}")
            return v(*a, **k)

        return wrapped


def _quote(market: MarketId) -> Decision:
    return Decision(market, DecisionKind.QUOTE, "quote_ok", "F 1.1c", None, None, Prob(0.011), Prob(0.05),
                    Prob(0.02), QuotePair(bid=Micros(10_000), ask=Micros(40_000), size=Usd(1.0)), None)


class QuoteStrategy:
    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        return [_quote(v.market.market)]


class HoldAll:
    """A fixed Hold strategy: tests of the record and status plumbing do not test the strategy."""

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        f = v.fair
        return [Decision(v.market.market, DecisionKind.HOLD, "hold_fake", "fixed hold", None, None,
                         f.fair if f else None, f.u if f else None, None, None, None)]


def use_hold_strategy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: HoldAll())


class ApproveAll(RiskGate):
    def check(self, decisions: Sequence[Decision], *a: object, **k: object) -> GateVerdict:
        return GateVerdict(approved=tuple(decisions), fired=())


class Proceed(Reviewer):
    def needs_review(self, d: Decision, now: datetime) -> bool:
        return True

    def review(self, d: Decision, gate_context: dict[str, object], now: datetime) -> ReviewResult:
        return ReviewResult(verdict="proceed", code="ok", cost_usd=Usd(0.0))


class OneResendDue(OrderLedger):
    """One resend due, and the walking market `ready` (so the tick ends its Reprice, R23 Q-02-4)."""

    def due_resends(self, now: datetime) -> list[IntentId]:
        return [IntentId("i-old")]

    def view(self) -> LedgerView:
        return LedgerView(orders=(), inventory={}, repricing={WALKING_MARKET: ("ready", IntentId("i-r"))})


TICK_ORDER = [
    "agent.apply_requests", "read.get_markets", "identity_check", "ref_requests", "feeds.poll", "read.get_book",
    "tracker.observe", "ledger.reconcile", "ex.resend_cancels", "fair_price", "strategy.decide", "risk.check",
    "reviewer.review", "recheck", "ex.apply", "ledger.reprice_finished", "log.submit", "store.append",
]


def _spy_function(monkeypatch: pytest.MonkeyPatch, mod: object, fn: str, calls: list[str]) -> None:
    real: Callable[..., object] = getattr(mod, fn)

    def spy(*a: object, **k: object) -> object:
        calls.append(fn)
        return real(*a, **k)

    monkeypatch.setattr(mod, fn, spy)


def test_tick_calls_every_step_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Fakes make every step fire once (one market, one Quote); spies record the order (spec 7.1)."""
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    calls: list[str] = []
    ag.strategy = Spy("strategy", QuoteStrategy(), calls)  # type: ignore[assignment]
    ag.risk = Spy("risk", ApproveAll(ag.policy, ag.store), calls)  # type: ignore[assignment]
    ag.reviewer = Spy("reviewer", Proceed(ag.policy, ag.reviewer.llm, ag.store), calls)  # type: ignore[assignment]
    ag.ledger = Spy("ledger", OneResendDue(ag.policy, ag.store), calls)  # type: ignore[assignment]
    for name in ("read", "feeds", "tracker", "ex", "log", "store"):
        setattr(ag, name, Spy(name, getattr(ag, name), calls))
    real_apply = ag.apply_requests

    def apply_spy(now: datetime) -> object:
        calls.append("agent.apply_requests")
        return real_apply(now)

    monkeypatch.setattr(ag, "apply_requests", apply_spy)
    _spy_function(monkeypatch, mercatrix.identity.check, "identity_check", calls)
    _spy_function(monkeypatch, mercatrix.identity.check, "ref_requests", calls)
    _spy_function(monkeypatch, pricer_mod, "fair_price", calls)
    monkeypatch.setattr(review_mod, "recheck", _passthrough_recheck(calls))

    out = ag.tick(NOW)

    steps = [c for c in calls if c in TICK_ORDER]
    assert steps == TICK_ORDER
    assert [d.kind for d in out] == [DecisionKind.QUOTE]
    # each own-state read happens after the book read, the ledger before the strategy
    assert calls.index("read.get_portfolio") < calls.index("ledger.reconcile")
    assert calls.index("ledger.due_resends") < calls.index("ex.resend_cancels")


def _passthrough_recheck(calls: list[str]) -> Callable[..., Decision]:
    def recheck(d: Decision, *a: object, **k: object) -> Decision:
        calls.append("recheck")
        return d

    return recheck


def test_tick_appends_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    assert list(ag.store.events("status")) == []
    ag.tick(NOW)
    ev = list(ag.store.events("status"))
    assert len(ev) == 1
    data = ev[0].data
    assert ev[0].at == NOW
    assert data["run_id"] == ag.run_id
    assert data["uaid"] == ag.uaid
    assert data["at"] == "2026-12-05T12:00:00Z"
    assert data["mode"] == "PAPER"
    assert data["policy_hash"] == ag.policy_hash_hex
    rows = data["markets"]
    assert isinstance(rows, list) and len(rows) == 1
    assert rows[0]["market"] == WALKING_MARKET
    assert rows[0]["last_kind"] == "hold"
    q = ag.feeds.latest(walking_dated_key())  # identity keys it with the target time
    assert q is not None
    assert rows[0]["fair"] == q.yes_prob  # F from the recorded Deribit quote (one source: F is its price)


class TwoMarketRead:
    """Two markets; the walking-path book holds one own order, one Seed bid, one foreign bid, one foreign NO."""

    OTHER = PrismMarket(MarketId("m-other"), "Other market", "rules", NOW + timedelta(days=1), Micros(10_000))

    def get_markets(self) -> list[PrismMarket]:
        return [WALKING_PRISM_MARKET, self.OTHER]

    def get_book(self, market: MarketId) -> Book:
        if market != WALKING_MARKET:
            return Book(market, (), NOW)
        orders = (
            BookOrder(IntentId("own-1"), "0.0.1", "BUY_YES", Micros(450_000), Shares(2_222_222), Shares(0),
                      Shares(2_222_222), None),
            BookOrder(IntentId("seed-1"), SEED, "BUY_YES", Micros(520_000), Shares(10_000_000), Shares(0),
                      Shares(10_000_000), None),
            BookOrder(IntentId("f-1"), "0.0.777", "BUY_YES", Micros(400_000), Shares(5_000_000), Shares(1_250_000),
                      Shares(3_750_000), None),
            BookOrder(IntentId("f-2"), "0.0.778", "BUY_NO", Micros(300_000), Shares(10_000_000), Shares(0),
                      Shares(10_000_000), None),
        )
        return Book(market, orders, NOW)

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return Portfolio((), {}, True)


class OwnBid(OrderLedger):
    def view(self) -> LedgerView:
        own = OwnOrder(IntentId("own-1"), None, WALKING_MARKET, "BUY_YES", Micros(450_000), Shares(2_222_222), Shares(0),
                       OrderState.OPEN, 0, NOW, NOW, None, None, Prob(0.5), None, 0)
        return LedgerView(orders=(own,), inventory={}, repricing={})


def test_status_has_market_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.read = TwoMarketRead()  # type: ignore[assignment]
    ag.ledger = OwnBid(ag.policy, ag.store)
    ag.tick(NOW)
    rows = {r["market"]: r for r in next(iter(ag.store.events("status"))).data["markets"]}  # type: ignore[union-attr]
    assert set(rows) == {WALKING_MARKET, "m-other"}  # one row per market
    w = rows[WALKING_MARKET]
    assert w["title"] == WALKING_PRISM_MARKET.title
    assert (w["best_bid"], w["best_ask"]) == (520_000, 700_000)  # BUY_NO 30c = YES ask 70c
    assert (w["our_bid"], w["our_ask"]) == (450_000, None)
    # other orders only (own intent left out), as YES price, remaining size in USD (R129), Seed flag
    assert sorted(map(tuple, w["foreign"])) == [(400_000, 1.5, False), (520_000, 5.2, True), (700_000, 3.0, False)]
    assert w["pulled"] is False
    o = rows["m-other"]
    assert (o["best_bid"], o["best_ask"], o["foreign"], o["fair"]) == (None, None, [], None)


def test_e2e_tick_real_parts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R91: build -> startup -> tick through whatever parts are real today; one PAPER tick writes `config`
    then one record, both served by GET /records. Every merge keeps this green."""
    use_recorded_feeds(monkeypatch)
    use_proceed_veto(monkeypatch)
    from fastapi.testclient import TestClient

    from mercatrix.web import make_app

    ag = _build(tmp_path)
    if getattr(risk_mod, "STUB", False):  # lifts by itself when the real RiskGate lands (ticket 4a)
        ag.risk = ApproveAll(ag.policy, ag.store)
    ag.startup()
    out = ag.tick(NOW)
    assert [d.market for d in out] == [WALKING_MARKET]
    recs = _records(tmp_path)
    assert [r["k"] for r in recs][:1] == ["config"] and len(recs) == 2
    assert out[0].kind == DecisionKind.QUOTE  # the Decision after the veto review and the re-check
    assert recs[1]["m"] == WALKING_MARKET
    # the real strategy's Quote passes the real veto review (fake LLM client: proceed, R92) and reaches the log;
    # until 4a the executor's stop check blocks every place, so the record says so
    assert recs[1]["rv"] == {"v": "proceed", "c": "ok"}
    assert (recs[1]["k"], recs[1]["code"]) == (("hold", "stop_requested") if getattr(risk_mod, "STUB", False)
                                               else ("quote", "quote"))
    assert recs[1]["mc"] == "ADJUSTABLE" and recs[1]["u"] > 0
    # R130: the record carries the reference fields from pricer.record_extras (Deribit used, dip-to-60k rejected)
    assert recs[1]["ref"] == [record_ref(walking_dated_key())]
    assert len(recs[1]["rj"]) == 1 and recs[1]["rj"][0].startswith("polymarket:")
    assert recs[1]["rn"] == 2 and recs[1]["src1"] is True and len(recs[1]["rh"]) == 3
    q = ag.feeds.latest(walking_dated_key())  # identity keys it with the target time
    assert q is not None
    assert recs[1]["f"] == round(q.yes_prob * 100, 1)  # F came through the feeds and the pricer
    assert recs[1]["ph"] == ag.policy_hash_hex[:8]
    assert recs[1]["t"] == "2026-12-05T12:00:00Z"
    assert len(list(ag.store.events("status"))) == 1
    # the network block ends here: the in-process ASGI client needs asyncio's local socketpair
    monkeypatch.undo()
    served = TestClient(make_app(ag.policy, ag.rt.jsonl_path)).get("/records").json()
    assert [s["rec"] for s in served if s["rec"]["k"] != "identity"] == recs  # identity: ticket 5
    assert [s["seq"] for s in served] == [1, 2, 3]


def test_factory_swap_through_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R90 (01a gate note): a swapped make_strategy changes what Agent.tick does and logs; agent.py unchanged."""
    use_recorded_feeds(monkeypatch)
    agent_src = Path(agent_mod.__file__).read_bytes()

    class RefuseAll:
        def decide(self, v: MarketView, p: Policy) -> list[Decision]:
            return [Decision(v.market.market, DecisionKind.REFUSE, "fake_refuse", "fake", "clause", None, None,
                             None, None, None, None)]

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    before = _build(tmp_path / "a")
    before.startup()
    decided: list[Decision] = []
    real_decide = before.strategy.decide

    def spy(v: MarketView, p: Policy) -> list[Decision]:
        out = real_decide(v, p)
        decided.extend(out)
        return out

    monkeypatch.setattr(before.strategy, "decide", spy)
    before.tick(NOW)
    assert [(d.kind, d.code) for d in decided] == [(DecisionKind.QUOTE, "quote")]  # the real strategy
    monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: RefuseAll())
    after = _build(tmp_path / "b")
    after.startup()
    assert [(d.kind, d.code) for d in after.tick(NOW)] == [(DecisionKind.REFUSE, "fake_refuse")]
    assert _records(tmp_path / "b")[-1]["code"] == "fake_refuse"
    assert Path(agent_mod.__file__).read_bytes() == agent_src


class CountingChain(StubChain):
    def __init__(self) -> None:
        self.hcs_calls = 0

    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> Any:
        self.hcs_calls += 1
        return super().hcs_submit(topic, message, timeout_s)


def test_paper_never_submits_hcs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    import mercatrix.venue as venue_mod

    chain = CountingChain()
    real = venue_mod.make_venue

    def with_counting_chain(*a: Any, **k: Any) -> Any:
        read, orders, _c, signer, tracker = real(*a, **k)
        return read, orders, chain, signer, tracker

    monkeypatch.setattr(venue_mod, "make_venue", with_counting_chain)
    ag = _build(tmp_path)
    assert isinstance(ag.log, JsonlLog)
    ag.startup()
    ag.tick(NOW)
    ag.tick(NOW)
    assert chain.hcs_calls == 0
    assert [r["k"] for r in _records(tmp_path)] == ["config", "hold"]  # R50: the same Hold is not logged twice


def test_no_stub_agent() -> None:
    """R91: the agent module is real (tick order R109, run loop R124)."""
    assert not hasattr(agent_mod, "STUB")
