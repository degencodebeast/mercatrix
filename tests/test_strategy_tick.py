"""R63 through agent.tick: a market that appears in a later tick gets its Identity check and a Quote from the real
strategy (decide() output, before the RiskGate; the risk stub drops new orders until ticket 4a)."""

from __future__ import annotations

import dataclasses
import json
from datetime import timedelta
from pathlib import Path

import pytest
from test_tick import NOW, ApproveAll, _build
from walking_feeds import use_recorded_feeds

import mercatrix.identity.check
from mercatrix import risk as risk_mod
from mercatrix.domain import Decision, DecisionKind, MarketId, MarketView, PrismMarket
from mercatrix.hcslog import read_paper_log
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


def test_rh_short_refs_join(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R130: each `rh` entry is the first 8 hex of the full hash in the matching identity_result event, in
    [venue, *ref, *rj] order, so a reader joins the record to the rule texts on the prefix."""
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    if getattr(risk_mod, "STUB", False):  # lifts by itself at 4a
        ag.risk = ApproveAll(ag.policy, ag.store)
    ag.startup()
    ag.tick(NOW)
    rec = next(json.loads(r) for _, r in read_paper_log(ag.rt.jsonl_path)
               if json.loads(r).get("m") == WALKING_MARKET)
    events = {e.data["rr"]: e.data for e in ag.store.events("identity_result")
              if e.data["market"] == WALKING_MARKET and e.data["rr"]}
    order = [*rec["ref"], *rec["rj"]]
    assert len(order) == 2 and set(order) <= set(events)
    venue = {events[rr]["venue_hash"] for rr in order}
    assert len(venue) == 1
    want = [next(iter(venue))[:8]] + [events[rr]["ref_hash"][:8] for rr in order]
    assert rec["rh"] == want
    assert all(len(h) == 8 for h in rec["rh"]) and len(next(iter(venue))) == 64
