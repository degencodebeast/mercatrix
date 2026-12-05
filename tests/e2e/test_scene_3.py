"""R92 scene 3 (ticket 8): reads the rules. The BTC market is priced from Deribit (ADJUSTABLE) while
Polymarket "dip to 60k in December" is a Rejected reference with its clause (R60, R87).

agent.build() with every real module; fakes only at external I/O ports: feeds over recorded-shape
HTTP fixtures (httpx MockTransport), the RuleReader port over recorded P3 reads. Skips itself while
a module it needs is still a stub (the agent tick, ticket 1b; the strategy, ticket 9).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY
from identity_fakes import walking_reader
from test_feeds_make import router as feed_router

from mercatrix import agent as agent_mod
from mercatrix import strategy as strategy_mod
from mercatrix.domain import DecisionKind, Usd
from mercatrix.feeds import hub as feeds_hub
from mercatrix.feeds.polymarket import DIP_60K_SLUG
from mercatrix.identity import rules as rules_mod
from mercatrix.identity.rules import RuleBook, SpendMeter
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.walking_path import WALKING_MARKET, WALKING_REF_KEY

DIP_CLAUSE = "observation single_reading vs any_time_in_period (other event)"


@pytest.mark.skipif(agent_mod.STUB, reason="agent tick stub (ticket 1b)")
@pytest.mark.skipif(strategy_mod.STUB, reason="strategy stub (ticket 9)")
def test_scene_3_rejected_reference_with_clause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    real_feeds = feeds_hub.make_feeds
    monkeypatch.setattr(feeds_hub, "make_feeds",
                        lambda p, rt: real_feeds(p, rt, transport=httpx.MockTransport(feed_router)))
    monkeypatch.setattr(
        rules_mod, "make_rule_book",
        lambda p, secrets, store, record_texts: RuleBook(
            walking_reader(), SpendMeter(store, "agent", Usd(4.0)), store, record_texts, max_gap_h=p.max_gap_h),
    )
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    decisions = ag.tick(datetime(2026, 12, 5, 8, 0, 10, tzinfo=UTC))

    btc = [d for d in decisions if d.market == WALKING_MARKET]
    assert btc and btc[0].kind == DecisionKind.QUOTE  # not a Refuse: Deribit is still usable
    ids = {e.data["ref"]: e.data for e in ag.store.events("identity_result") if e.data["market"] == WALKING_MARKET}
    dip = ids[f"polymarket|{DIP_60K_SLUG}|"]
    assert dip["match"] == "DIFFERENT" and dip["clause"] == DIP_CLAUSE
    assert ids[f"deribit|{WALKING_REF_KEY.market}|{WALKING_REF_KEY.strike_or_bucket}"]["match"] == "ADJUSTABLE"
    # the BTC Quote record carries the reference field
    recs = [json.loads(line) for line in Path(rt.jsonl_path).read_text().splitlines()]
    assert any(r.get("k") == "quote" and r.get("m") == WALKING_MARKET and "ref" in r for r in recs)
