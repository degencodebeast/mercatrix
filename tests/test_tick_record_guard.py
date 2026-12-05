"""M2b (R6, R114): agent.tick encodes and size-checks every Decision record BEFORE the executor acts. A decision
whose record cannot be encoded becomes a Hold with no send and a short fixed-reason record; no encoding
exception escapes the tick."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from test_tick import NOW, ApproveAll, _build, _records
from walking_feeds import use_recorded_feeds

from mercatrix.domain import (
    Decision,
    DecisionKind,
    IntentId,
    MarketId,
    MarketView,
    Micros,
    Prob,
    QuotePair,
    SubmitResult,
    Usd,
)
from mercatrix.policy import Policy
from mercatrix.walking_path import WALKING_MARKET

BAD_TEXT = "bad \ud800 text"  # a lone surrogate: the record encoder cannot write it as UTF-8


class SpyEx:
    def __init__(self) -> None:
        self.applied: list[Decision] = []

    def apply(self, d: Decision) -> list[SubmitResult]:
        self.applied.append(d)
        return [SubmitResult(IntentId(f"i-{len(self.applied)}"), None, "ACCEPTED")]

    def resend_cancels(self, intents: Sequence[IntentId]) -> None:
        return None

    def as_sent(self, d: Decision) -> Decision:  # ticket 3 executor API
        return d

    def take_halts(self) -> list[tuple[str, str]]:  # ticket 3 executor API
        return []


def _pull(market: MarketId, reason: str = "risk", clause: str | None = None) -> Decision:
    """A Pull: acting and never reviewed, so it reaches the executor straight from the gate."""
    return Decision(market, DecisionKind.PULL, "pull_test", reason, clause, None, Prob(0.4), Prob(0.05), Prob(0.02),
                    None, None)


def _cancel(market: MarketId, reason: str) -> Decision:
    return Decision(market, DecisionKind.REPRICE, "reprice_cancel", reason, None, None, Prob(0.4), Prob(0.05),
                    Prob(0.02), None, None, reprice_id=IntentId("i-0"), reprice_phase="cancel")


class Scripted:
    def __init__(self, out: list[Decision]) -> None:
        self.out = out

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        return list(self.out) if v.market.market == WALKING_MARKET else []


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, out: list[Decision]) -> tuple[object, SpyEx]:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.strategy = Scripted(out)
    ag.startup()  # the startup cancel-all uses the real executor; the spy replaces it after
    ex = SpyEx()
    ag.ex = ex  # type: ignore[assignment]
    return ag, ex


def test_unencodable_record_holds_no_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag, ex = _agent(tmp_path, monkeypatch, [_pull(WALKING_MARKET, reason=BAD_TEXT)])
    out = ag.tick(NOW)  # type: ignore[attr-defined]
    assert ex.applied == []  # nothing reached the venue
    assert [(d.kind, d.code) for d in out] == [(DecisionKind.HOLD, "record_error")]
    assert out[0].quote is None and out[0].take is None
    recs = _records(tmp_path)
    assert [(r["k"], r.get("code")) for r in recs] == [("config", None), ("hold", "record_error")]
    assert recs[1]["why"] == "record could not be encoded; nothing sent" and recs[1]["m"] == WALKING_MARKET


def test_record_error_never_crashes_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Several bad records (lone surrogate in why and in cl, a Quote whose fields cannot fit 1024 B) and one good
    record in the same tick: the tick ends, the good decision is sent and logged, the bad ones are Holds."""
    huge = Decision(WALKING_MARKET, DecisionKind.PULL, "pull_test", "ok", None, None, Prob(0.4), Prob(0.05),
                    Prob(0.02), QuotePair(bid=Micros(10_000), ask=None, size=Usd(1.0)), None,
                    reprice_id=IntentId("x" * 2000))  # rid is not cut: the record is over 1024 B
    good = _cancel(WALKING_MARKET, "fine")
    ag, ex = _agent(tmp_path, monkeypatch, [_pull(WALKING_MARKET, reason=BAD_TEXT),
                                            _pull(WALKING_MARKET, clause=BAD_TEXT), huge, good])
    out = ag.tick(NOW)  # type: ignore[attr-defined]
    assert [d.code for d in out] == ["record_error", "record_error", "record_error", "reprice_cancel"]
    assert ex.applied == [good]
    recs = _records(tmp_path)
    assert [r.get("code") for r in recs[1:]] == ["record_error", "record_error", "record_error", "reprice_cancel"]
    assert all(len(json.dumps(r)) < 1024 for r in recs)
    assert len(list(ag.store.events("status"))) == 1  # type: ignore[attr-defined]
    ag.tick(NOW + timedelta(seconds=10))  # type: ignore[attr-defined]  # and the next tick runs too


def test_refuse_with_cancel_reaches_executor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            no_network: None) -> None:
    """R134: a Refuse or Hold that carries cancels is acting: the risk gate (the stub included) keeps it, the
    executor gets it, and the record is one decision with rph/rid."""
    refuse = Decision(WALKING_MARKET, DecisionKind.REFUSE, "rejected_reference", "no usable reference; cancel",
                      "clause", None, None, None, None, None, None, reprice_id=IntentId("i-a"), reprice_phase="cancel")
    hold = Decision(WALKING_MARKET, DecisionKind.HOLD, "no_fair_price", "F not usable; cancel", None, None, None,
                    None, None, None, None, reprice_id=IntentId("i-b"), reprice_phase="cancel")
    plain = Decision(WALKING_MARKET, DecisionKind.HOLD, "resting", "rests", None, None, None, None, None, None, None)
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)  # the stub RiskGate: it drops new orders, never a cancel
    ag.strategy = Scripted([refuse, hold, plain])  # type: ignore[assignment]
    ag.startup()  # the startup cancel-all uses the real executor; the spy replaces it after
    ex = SpyEx()
    ag.ex = ex  # type: ignore[assignment]
    out = ag.tick(NOW)
    assert ex.applied == [refuse, hold]
    assert [d.code for d in out] == ["rejected_reference", "no_fair_price", "resting"]
    recs = _records(tmp_path)[1:]
    assert [(r["k"], r.get("rph"), r.get("rid")) for r in recs] == [("refuse", "cancel", "i-a"),
                                                                    ("hold", "cancel", "i-b"), ("hold", None, None)]


def test_refuse_record_has_no_stale_refs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R130 guard (agent: `if d.fair is not None`): a Refuse has no F, so its record never carries the PriceBook's
    last F as used refs: no `ref`, no `src1`, and `rh` holds only the venue text and the Rejected refs' texts.
    The Rejected references (`rj`) come from the Identity check, not from F, so they stay (R60)."""
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    refuse = Decision(WALKING_MARKET, DecisionKind.REFUSE, "no_usable_reference", "no F", "no_usable_reference",
                      None, None, None, None, None, None)
    ag.strategy = Scripted([refuse])  # type: ignore[assignment]
    ag.startup()
    ag.tick(NOW)
    assert ag.prices.latest(WALKING_MARKET) is not None  # a finite F exists in the PriceBook
    rec = _records(tmp_path)[1]
    assert rec["k"] == "refuse"
    assert "ref" not in rec and "src1" not in rec
    assert all(r.startswith("polymarket:") for r in rec["rj"]) and rec["rn"] == len(rec["rj"])
    assert len(rec["rh"]) == 1 + len(rec["rj"])
