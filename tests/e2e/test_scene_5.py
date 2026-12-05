"""R92 scene 5 (ticket 10): the kit at run start. `config` (policy hash) -> `identity` -> the first Quote with its
veto record (`rv` = proceed).

agent.build() with every real module; fakes only at external I/O ports: feeds over recorded-shape HTTP fixtures,
the RuleReader over recorded P3 reads, and the Anthropic client of the real VetoReviewer (it says proceed). Skips
itself while a module it needs is still a stub: the RiskGate (it drops every Quote, ticket 4a) and the record log
(the `identity` record at start, ticket 5).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from veto_fakes import use_proceed_veto
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import hcslog as hcslog_mod
from mercatrix import review as review_mod
from mercatrix import risk as risk_mod
from mercatrix.domain import DecisionKind
from mercatrix.hcslog import read_paper_log
from mercatrix.records import uaid_ref
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.walking_path import WALKING_MARKET

NOW = datetime(2026, 12, 5, 8, 0, 10, tzinfo=UTC)
STUBS = [m.__name__ for m in (risk_mod, hcslog_mod, review_mod) if getattr(m, "STUB", False)]


@pytest.mark.skipif(bool(STUBS), reason=f"stubs: {', '.join(STUBS)} (risk drops every Quote, 4a; identity, 5)")
def test_scene_5_config_identity_first_quote_rv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
                                               ) -> None:
    use_recorded_feeds(monkeypatch)
    msgs = use_proceed_veto(monkeypatch)
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    ag.startup()
    out = [d for d in ag.tick(NOW) if d.market == WALKING_MARKET]
    assert [d.kind for d in out] == [DecisionKind.QUOTE]
    assert len(msgs.calls) == 1  # the first Quote was reviewed by the (fake-client) LLM

    recs = [json.loads(rec) for _, rec in read_paper_log(rt.jsonl_path)]
    assert [r["k"] for r in recs[:2]] == ["config", "identity"]
    assert recs[0]["ph"] == ag.policy_hash_hex  # the full policy hash in `config`
    q = [r for r in recs if r["k"] == "quote" and r["m"] == WALKING_MARKET]
    assert len(q) == 1 and q[0]["rv"] == {"v": "proceed", "c": "ok"}
    assert q[0]["ph"] == ag.policy_hash_hex[:8] and q[0]["id"] == uaid_ref(ag.uaid)
    assert [e.data["verdict"] for e in ag.store.events("review")] == ["proceed"]
