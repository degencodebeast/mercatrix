"""R92 scene 4 (ticket 9): the take slot. The BTC market has a Seed account's 52c bid far above F: Hold
`venue_seed` with size x gap and the staleness result (never a Take, R64), and in the same tick our ask that
would cross that bid is its own Hold `would_cross` (R10, one Decision per record, R5).

agent.build() with every real module; fakes only at external I/O ports: feeds over recorded-shape HTTP fixtures,
the RuleReader over recorded P3 reads, and the Prism book read. Skips itself while the BookTracker is a stub
(its snapshot gives no foreign order to the strategy).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix.domain import Book, BookOrder, DecisionKind, IntentId, MarketId, Micros, Shares
from mercatrix.hcslog import read_paper_log
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue import book as book_mod
from mercatrix.walking_path import WALKING_MARKET

SEED = "0.0.10942344"
NOW = datetime(2026, 12, 5, 8, 0, 10, tzinfo=UTC)
SEED_BID = BookOrder(IntentId("seed-bid-52"), SEED, "BUY_YES", Micros(520_000), Shares(4_000_000), Shares(0),
                     Shares(4_000_000), None)  # 4 shares


@pytest.mark.skipif(getattr(book_mod, "STUB", False), reason="BookTracker stub (ticket 2/3)")
def test_scene_4_venue_seed_and_would_cross(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
                                           ) -> None:
    use_recorded_feeds(monkeypatch)
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))

    def book(market: MarketId) -> Book:
        orders = (SEED_BID,) if market == WALKING_MARKET else ()
        return Book(market=market, orders=orders, read_at=NOW)

    monkeypatch.setattr(ag.read, "get_book", book)
    ag.startup()
    decisions = [d for d in ag.tick(NOW) if d.market == WALKING_MARKET]

    codes = [(d.kind, d.code) for d in decisions]
    assert (DecisionKind.HOLD, "venue_seed") in codes and (DecisionKind.HOLD, "would_cross") in codes
    assert all(d.kind != DecisionKind.TAKE for d in decisions)
    seed = next(d for d in decisions if d.code == "venue_seed")
    assert seed.take is not None and seed.take.target == "seed-bid-52"
    assert seed.take.staleness.size_x_gap_usd > 0
    recs = [json.loads(rec) for _, rec in read_paper_log(rt.jsonl_path)]
    vs = [r for r in recs if r.get("code") == "venue_seed" and r.get("m") == WALKING_MARKET]
    assert len(vs) == 1 and {"tk", "tkn", "sp", "sxg"} <= set(vs[0])
    assert vs[0]["tk"]["id"] == "seed-bid-52"
    assert any(r.get("code") == "would_cross" and r.get("m") == WALKING_MARKET for r in recs)
