"""R92 scene 8 (ticket 5): the record count from the mirror node. The agent runs with every real module and the real
HcsLog over a FakeChain; a fake mirror node (httpx MockTransport) serves that chain's topic. The count a judge
reads there equals what the agent logged, in order: `config`, `identity`, then the Decision records.

Fakes only at external I/O ports: feeds over recorded-shape HTTP fixtures, the Anthropic client of the veto review,
the chain (no HCS write) and the mirror node (no network). Skips itself while a module it needs is a stub.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY
from veto_fakes import use_proceed_veto
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import hcslog as hcslog_mod
from mercatrix import metrics
from mercatrix import review as review_mod
from mercatrix import risk as risk_mod
from mercatrix.hcslog import HcsLog
from mercatrix.records import uaid_ref
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue.fake import FakeChain
from mercatrix.walking_path import WALKING_MARKET

TOPIC = "0.0.7001"
NOW = datetime(2026, 12, 5, 8, 0, 10, tzinfo=UTC)
STUBS = [m.__name__ for m in (risk_mod, hcslog_mod, review_mod) if getattr(m, "STUB", False)]


@pytest.mark.skipif(bool(STUBS), reason=f"stubs: {', '.join(STUBS)} (risk drops every Quote, 4a; HcsLog, 5)")
def test_scene_8_record_count_from_mirror_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
                                              ) -> None:
    use_recorded_feeds(monkeypatch)
    use_proceed_veto(monkeypatch)
    chain = FakeChain()
    monkeypatch.setattr(
        hcslog_mod, "make_record_log",
        lambda p, _chain, _topic, _path, uaid, **_kw: HcsLog(TOPIC, chain, uaid, hold_every=p.hold_log_every),
    )
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=TOPIC, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    ag.startup()
    for i in range(3):
        ag.tick(NOW + timedelta(seconds=10 * i))

    def mirror(req: httpx.Request) -> httpx.Response:  # the public read a judge makes
        assert req.url.path == f"/api/v1/topics/{TOPIC}/messages"
        rows = [{"sequence_number": i + 1, "message": base64.b64encode(m).decode()}
                for i, m in enumerate(chain.topics.get(TOPIC, []))]
        return httpx.Response(200, json={"messages": rows, "links": {"next": None}})

    recs = metrics.fetch_topic_records(TOPIC, "https://mirror.invalid", transport=httpx.MockTransport(mirror))
    assert len(recs) == len(chain.topics[TOPIC]) == ag.log.last_sequence()
    kinds = [r.fields["k"] for r in recs]
    assert kinds[:2] == ["config", "identity"] and kinds.count("config") == kinds.count("identity") == 1
    assert "quote" in kinds
    ident = recs[1].fields["id"]
    assert ident == ag.uaid and recs[0].fields["id"] == uaid_ref(ag.uaid)
    assert all(r.fields["id"] == uaid_ref(ag.uaid) for r in recs[2:] if r.fields["k"] != "state")
    assert all(len(json.dumps(r.fields, separators=(",", ":"), ensure_ascii=False).encode()) < 1024 for r in recs)
    assert [o.market for o in metrics.compute(recs, (NOW, NOW + timedelta(seconds=30)))] == [WALKING_MARKET]
