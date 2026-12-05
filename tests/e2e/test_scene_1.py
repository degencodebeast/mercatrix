"""R92 scene 1 (ticket 9): the money shot, a live Reprice. Tick 1 quotes the market; F moves toward our order;
the next tick logs the Reprice cancel phase; once the cancel is final the place phase follows with the same
reprice tag (`rid`, R23, R66).

agent.build() with every real module; fakes only at external I/O ports: feeds over recorded-shape HTTP fixtures
(F moved by scripting the reference quote), the RuleReader over recorded P3 reads, and the PAPER venue. Skips
itself while a module the path needs is still a stub: venue (FakePrism), ledger, executor, the RiskGate (its
stub drops every Quote) or the veto review (its stub holds the first Quote).
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from veto_fakes import use_proceed_veto
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import executor as executor_mod
from mercatrix import ledger as ledger_mod
from mercatrix import review as review_mod
from mercatrix import risk as risk_mod
from mercatrix import venue as venue_mod
from mercatrix.domain import DecisionKind, Prob, RefKey, RefQuote
from mercatrix.hcslog import read_paper_log
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.walking_path import WALKING_MARKET

T0 = datetime(2026, 12, 5, 8, 0, 0, tzinfo=UTC)
STUBS = [m.__name__ for m in (venue_mod, ledger_mod, executor_mod, risk_mod, review_mod) if getattr(m, "STUB", False)]


@pytest.mark.skipif(bool(STUBS), reason=f"stubs: {', '.join(STUBS)} (tickets 2, 3, 4a, 10)")
def test_scene_1_reprice_with_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_proceed_veto(monkeypatch)  # the first Quote is reviewed (R68): a recorded proceed at the LLM port
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    script = {"p": 0.40, "t": T0}
    real_latest = ag.feeds.latest

    def latest(key: RefKey) -> RefQuote | None:  # the reference price, scripted per tick
        q = real_latest(key)
        return None if q is None else dataclasses.replace(q, yes_prob=Prob(script["p"]), read_at=script["t"])

    monkeypatch.setattr(ag.feeds, "latest", latest)
    ag.startup()

    first = [d for d in ag.tick(T0) if d.market == WALKING_MARKET]
    assert [d.kind for d in first] == [DecisionKind.QUOTE]

    rid = None
    phases: list[str] = []
    for i in range(1, 8):  # F jumps 5c down toward our bid, then the cancel goes final over the book reads
        t = T0 + timedelta(seconds=10 * i)
        script.update(p=0.35, t=t)
        for d in ag.tick(t):
            if d.market == WALKING_MARKET and d.kind == DecisionKind.REPRICE:
                phases.append(d.reprice_phase or "")
                rid = rid or d.reprice_id
                assert d.reprice_id == rid
        if phases[-1:] == ["place"]:
            break
    assert phases == ["cancel", "place"]
    recs = [json.loads(rec) for _, rec in read_paper_log(rt.jsonl_path)]
    rp = [r for r in recs if r.get("k") == "reprice" and r.get("m") == WALKING_MARKET]
    assert [r["rph"] for r in rp] == ["cancel", "place"] and {r["rid"] for r in rp} == {rid}
