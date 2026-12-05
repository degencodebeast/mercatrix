"""R134(a) through agent.tick: fair / no fair alternating every tick must not churn on-chain cancels: at most one
cancel and no requote within 3 ticks. The counter lives in the RiskGate (Q-09-6 A); its stub returns {} until
ticket 4a, so this test skips itself while risk is a stub (R92 pattern)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path

import pytest
from test_tick import NOW, _build
from walking_feeds import use_recorded_feeds

from mercatrix import risk as risk_mod
from mercatrix.domain import DecisionKind, RefKey, RefQuote
from mercatrix.walking_path import WALKING_MARKET


@pytest.mark.skipif(getattr(risk_mod, "STUB", False), reason="risk stub: no side_resume counter (ticket 4a)")
def test_flapping_fair_no_churn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    real_latest = ag.feeds.latest
    flip = {"on": True}

    def latest(key: RefKey) -> RefQuote | None:
        q = real_latest(key)
        return q if flip["on"] or q is None else dataclasses.replace(q, yes_prob=float("nan"))

    monkeypatch.setattr(ag.feeds, "latest", latest)
    cancels = requotes = 0
    for i in range(4):
        flip["on"] = i % 2 == 0
        for d in ag.tick(NOW + timedelta(seconds=10 * i)):
            if d.market != WALKING_MARKET:
                continue
            cancels += d.reprice_phase == "cancel"
            requotes += i > 0 and d.kind == DecisionKind.QUOTE
    assert cancels <= 1 and requotes == 0


def test_market_view_side_resume_from_risk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          no_network: None) -> None:
    """Q-09-6 A: agent._market_view fills MarketView.side_resume from the RiskGate (stub: {})."""
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    assert ag.risk.side_resume(WALKING_MARKET) == {}
    seen: list[dict[str, int]] = []
    real = ag.strategy.decide
    monkeypatch.setattr(ag.risk, "side_resume", lambda m: {"BUY_YES": 1} if m == WALKING_MARKET else {})
    monkeypatch.setattr(ag.strategy, "decide", lambda v, p: seen.append(dict(v.side_resume)) or real(v, p))
    ag.startup()
    ag.tick(NOW)
    assert seen == [{"BUY_YES": 1}]
