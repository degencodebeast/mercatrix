"""R92 scene 6 (ticket 4a): Deribit goes stale -> only the BTC market is Pulled (the HBAR market, priced by the
Price model, keeps quoting); later stale ticks Hold `still_stale`; Deribit fresh again -> the BTC market resumes after
3 fresh ticks. The Trading state stays ACTIVE throughout (R31).

agent.build() with every real module; fakes only at external I/O ports: FakePrism behind the real Prism clients
(PAPER), feeds over the recorded HTTP fixtures (httpx MockTransport; Deribit answers HTTP 503 while "down"), the
RuleReader port over recorded P3 reads. Every module this scene needs is real, so it has no stub skip.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import PAPER_POLICY
from identity_fakes import prism_market
from test_feeds_make import router as feed_router
from venue_fakes import paper_order_fakes
from walking_feeds import fix_feed_clocks, use_recorded_rule_reads

from mercatrix import agent as agent_mod
from mercatrix.domain import DecisionKind, MarketId, TradingState
from mercatrix.feeds import hub as feeds_hub
from mercatrix.hcslog import read_paper_log
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_read import StubPrismRead
from mercatrix.walking_path import WALKING_MARKET

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
HBAR = MarketId("01a21f39-0000-7000-8000-00000000hbar")


def test_scene_6_deribit_stale_pulls_btc_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              no_network: None) -> None:
    deribit = {"down": False}

    def router(req: httpx.Request) -> httpx.Response:
        if req.url.host == "www.deribit.com" and deribit["down"]:
            return httpx.Response(503)
        return feed_router(req)

    real_feeds = feeds_hub.make_feeds
    monkeypatch.setattr(feeds_hub, "make_feeds", lambda p, rt: fix_feed_clocks(
        real_feeds(p, rt, transport=httpx.MockTransport(router)), lambda: T0))  # no wall clock
    use_recorded_rule_reads(monkeypatch)
    reads = FakePrism(upstream=StubPrismRead())  # PAPER reads (Q-06-2): the walking path plus an HBAR market
    reads.markets.append(prism_market("prism_hbar_dec16", HBAR, datetime(2026, 12, 16, 18, 0, tzinfo=UTC)))
    paper_order_fakes(monkeypatch, reads)
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    ag.startup()

    # tick 0 fresh; ticks 1-3 Deribit down (a 30 s block); ticks 4-7 fresh again
    by_tick: list[dict[MarketId, list[Any]]] = []
    for i in range(8):
        deribit["down"] = i in (1, 2, 3)
        out = ag.tick(T0 + timedelta(seconds=10 * i))
        by_tick.append({m: [d for d in out if d.market == m] for m in (WALKING_MARKET, HBAR)})
        assert ag.risk.state()[0] == TradingState.ACTIVE

    btc = [[(d.kind, d.code) for d in t[WALKING_MARKET]] for t in by_tick]
    hbar = [[d.kind for d in t[HBAR]] for t in by_tick]
    assert btc[1] == [(DecisionKind.PULL, "stale_reference")]
    assert btc[2] == btc[3] == [(DecisionKind.HOLD, "still_stale")]
    assert btc[4] == btc[5] == [(DecisionKind.HOLD, "stale_resume_wait")]
    assert all(c not in ("stale_reference", "still_stale", "stale_resume_wait") for _, c in btc[6])  # resumed
    ids = [e.data for e in ag.store.events("identity_result") if e.data["market"] == HBAR]
    assert [str(x["ref"]).split("|")[0] for x in ids if x["match"] != "DIFFERENT"] == ["price_model:HBAR"]
    assert all(DecisionKind.PULL not in k and k for k in hbar)  # the HBAR market is never Pulled
    assert len(list(ag.store.events("stale_episode"))) == 1
    assert list(ag.store.events("breaker_trip")) == []

    recs = [json.loads(r) for _, r in read_paper_log(rt.jsonl_path)]
    pulls = [r for r in recs if r["k"] == "pull"]
    assert [p["m"] for p in pulls] == [WALKING_MARKET]
    assert "deribit" in pulls[0]["why"]
    assert [r for r in recs if r["k"] == "state"] == []  # no Trading state change (R31)
    status = list(ag.store.events("status"))
    assert [row["pulled"] for row in status[2].data["markets"] if row["market"] == WALKING_MARKET] == [True]  # type: ignore[union-attr]
    assert [row["pulled"] for row in status[7].data["markets"] if row["market"] == WALKING_MARKET] == [False]  # type: ignore[union-attr]
