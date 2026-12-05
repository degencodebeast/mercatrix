"""R38: re-arm gates and the running agent applying `rearm_request` (ticket 4b). The real preflight, on a read-only
copy of the Policy file, over FakePrism and FakeChain."""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import PAPER_POLICY
from test_tick import NOW, Proceed, _rt
from test_tick_risk import FakeClock, Quote4060, _state_records
from venue_fakes import paper_order_fakes
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import pricer as pricer_mod
from mercatrix import review as review_mod
from mercatrix.domain import FairPrice, MarketId, Prob, TradingState, Usd
from mercatrix.secrets import Secrets
from mercatrix.store import StoreEvent
from mercatrix.walking_path import WALKING_MARKET


@pytest.fixture
def armed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> Iterator[Any]:
    pol = tmp_path / "policy.toml"
    shutil.copy(PAPER_POLICY, pol)
    pol.chmod(0o444)
    use_recorded_feeds(monkeypatch)
    paper_order_fakes(monkeypatch)
    ag = agent_mod.build(dataclasses.replace(_rt(tmp_path), policy_path=str(pol)), Secrets(role="agent"))
    clock = FakeClock()
    ag.ex.clock, ag.ex.sleep = clock.now, clock.sleep
    ag.strategy = Quote4060()
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    assert agent_mod.preflight_gate(ag, False, NOW) == 0
    ag.startup()
    yield ag


def _rearm(ag: Any, rid: str, at_s: int) -> str:
    ag.store.append(StoreEvent("rearm_request", NOW + timedelta(seconds=at_s), {"request_id": rid, "ack": "ok"}))
    ag.tick(NOW + timedelta(seconds=at_s + 1))
    return str([e for e in ag.store.events("request_applied") if e.data["request_id"] == rid][-1].data["result"])


def test_rearm_request_applied_by_agent(armed: Any, tmp_path: Path) -> None:
    """The CLI only appends a request; the running agent applies it (single writer): HALTED -> ACTIVE, one
    `request_applied`, one `state` record."""
    ag = armed
    ag.risk.halt("breaker_escalation", "3 trips", now=NOW)
    assert _rearm(ag, "r-1", 5) == "applied"
    assert ag.risk.state() == (TradingState.ACTIVE, "rearm")
    assert [r["cz"] for r in _state_records(tmp_path)][-1] == "rearm"


def test_rearm_gates(armed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ag = armed
    # a rearm while ACTIVE is refused
    assert _rearm(ag, "r-0", 2).startswith("refused")
    # not a runtime halt: refused
    ag.risk.halt("store_missing", "x", now=NOW + timedelta(seconds=3))
    assert "runtime halt" in _rearm(ag, "r-1", 5)
    assert ag.risk.state() == (TradingState.HALTED, "store_missing")


def test_rearm_refused_on_preflight_fail(armed: Any) -> None:
    ag = armed
    ag.risk.halt("preflight_fail", "x", now=NOW)
    ag.chain.hbar = 0.1
    assert _rearm(ag, "r-1", 5).startswith("refused: preflight failed")
    ag.chain.hbar = 27.0
    assert _rearm(ag, "r-2", 9) == "applied"  # a recorded preflight fail can be re-armed once it passes


def test_rearm_rebuilds_loss(armed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Loss is rebuilt from the Store in the rearm call: the daily stop reached -> refused; after F recovers -> applied."""
    ag = armed
    ag.store.append(StoreEvent("cash_adjust_request", NOW, {"request_id": "c", "usd": 10.0}))
    ag.chain.usdc = Usd(4.4 + 10.0 - 6.0)  # the 10-share fill below cost USD 6.00
    ag.store.append(StoreEvent("fill", NOW, {"fill_id": "f1", "intent": "i-1", "market": WALKING_MARKET,
                                             "side": "BUY_YES", "shares": 10_000_000, "price": 600_000, "fee_usd": 0.0}))
    now = NOW + timedelta(seconds=3)
    ag.prices.update(FairPrice(WALKING_MARKET, Prob(0.20), Prob(0.02), 0.001, (), now))
    ag.risk.halt("session_loss", "x", now=now)
    monkeypatch.setattr(pricer_mod, "fair_price", lambda m, ids, q, prev, n, p: (
        FairPrice(m, Prob(0.20), Prob(0.02), 0.001, (), n) if m == WALKING_MARKET else None))
    assert _rearm(ag, "r-1", 5) == "refused: daily loss at its stop"
    monkeypatch.setattr(pricer_mod, "fair_price", lambda m, ids, q, prev, n, p: (
        FairPrice(m, Prob(0.60), Prob(0.02), 0.001, (), n) if m == WALKING_MARKET else None))
    ag.tick(NOW + timedelta(seconds=15))  # a tick with the recovered F (the rearm reads the last tick's F)
    assert _rearm(ag, "r-2", 16) == "applied"
    assert MarketId(WALKING_MARKET)
