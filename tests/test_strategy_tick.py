"""R63 through agent.tick: a market that appears in a later tick gets its Identity check and a Quote from the real
strategy (decide() output, before the RiskGate; the risk stub drops new orders until ticket 4a)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path

import pytest
from test_tick import NOW, _build
from walking_feeds import use_recorded_feeds

import mercatrix.identity.check
from mercatrix.domain import Decision, DecisionKind, MarketId, MarketView, PrismMarket
from mercatrix.policy import Policy
from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET

NEW = MarketId("01a21f39-0000-7000-8000-000000000new")


def test_new_market_gets_identity_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    checked: list[MarketId] = []
    real_check = mercatrix.identity.check.identity_check

    def spy_check(m: PrismMarket, *a: object, **k: object) -> object:
        checked.append(m.market)
        return real_check(m, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(mercatrix.identity.check, "identity_check", spy_check)
    decided: list[Decision] = []
    real_decide = ag.strategy.decide

    def spy_decide(v: MarketView, p: Policy) -> list[Decision]:
        out = real_decide(v, p)
        decided.extend(out)
        return out

    monkeypatch.setattr(ag.strategy, "decide", spy_decide)
    listed = [WALKING_PRISM_MARKET]
    monkeypatch.setattr(ag.read, "get_markets", lambda: list(listed))

    ag.tick(NOW)
    assert checked == [WALKING_MARKET]
    assert [d.market for d in decided] == [WALKING_MARKET]

    listed.append(dataclasses.replace(WALKING_PRISM_MARKET, market=NEW))  # same rules, new market id
    checked.clear()
    decided.clear()
    ag.tick(NOW + timedelta(seconds=10))
    assert checked == [NEW]  # only the new market is checked; the known one uses its cached result
    new = [d for d in decided if d.market == NEW]
    assert [d.kind for d in new] == [DecisionKind.QUOTE]
    assert new[0].quote is not None and new[0].fair is not None
