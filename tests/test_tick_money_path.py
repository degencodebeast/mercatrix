"""Gate-01b M1: the money path in Agent.tick. Only gate-approved Decisions reach the executor; a veto hold
never sends; the executor gets exactly what review.recheck returns."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from test_tick import NOW, ApproveAll, Proceed, QuoteStrategy, _build, _records
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import review as review_mod
from mercatrix.domain import Decision, DecisionKind, Micros, ReviewResult, SubmitResult, Usd
from mercatrix.review import Reviewer
from mercatrix.risk import RiskGate


class RecordingEx:
    """Wraps the executor; keeps every Decision passed to apply()."""

    def __init__(self, target: Any) -> None:
        self._target = target
        self.applied: list[Decision] = []

    def apply(self, d: Decision) -> list[SubmitResult]:
        self.applied.append(d)
        return []

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._target, attr)


class VetoHold(Reviewer):
    def needs_review(self, d: Decision, now: datetime) -> bool:
        return True

    def review(self, d: Decision, gate_context: dict[str, object], now: datetime) -> ReviewResult:
        return ReviewResult(verdict="hold", code="llm_hold", cost_usd=Usd(0.0))


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, risk: type[RiskGate], reviewer: type[Reviewer]
           ) -> tuple[agent_mod.Agent, RecordingEx]:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = risk(ag.policy, ag.store)
    ag.reviewer = reviewer(ag.policy, ag.reviewer.llm, ag.store)
    ex = RecordingEx(ag.ex)
    ag.ex = ex  # type: ignore[assignment]
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    return ag, ex


def test_gate_drop_never_reaches_executor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """The (stub) RiskGate drops every Quote: nothing is sent and no Quote record is written."""
    ag, ex = _agent(tmp_path, monkeypatch, RiskGate, Proceed)
    out = ag.tick(NOW)
    assert out == []
    assert ex.applied == []
    assert [r["k"] for r in _records(tmp_path)] == ["config"]


def test_veto_hold_never_reaches_executor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag, ex = _agent(tmp_path, monkeypatch, ApproveAll, VetoHold)
    out = ag.tick(NOW)
    assert ex.applied == []
    assert [(d.kind, d.code) for d in out] == [(DecisionKind.HOLD, "veto_hold")]
    rec = _records(tmp_path)[-1]
    assert (rec["k"], rec["code"], rec["rv"]) == ("hold", "veto_hold", {"v": "hold", "c": "llm_hold"})
    assert "b" not in rec and "a" not in rec  # the veto removes the order fields (R69)


def test_executor_gets_recheck_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag, ex = _agent(tmp_path, monkeypatch, ApproveAll, Proceed)
    rechecked: list[Decision] = []

    def recheck(d: Decision, *a: object, **k: object) -> Decision:
        assert d.quote is not None
        new = dataclasses.replace(d, code="after_recheck",
                                  quote=dataclasses.replace(d.quote, bid=Micros(20_000)))
        rechecked.append(new)
        return new

    monkeypatch.setattr(review_mod, "recheck", recheck)
    ag.tick(NOW)
    assert len(rechecked) == 1
    assert len(ex.applied) == 1 and ex.applied[0] is rechecked[0]
    assert _records(tmp_path)[-1]["code"] == "after_recheck"
