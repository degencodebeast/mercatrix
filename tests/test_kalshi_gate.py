"""Gate 07k fix round: a Kalshi reference that is not usable for a market (failed or invalid read, DIFFERENT) must
never make that market a Fed market (R135, R60). Real make_feeds over the recorded Kalshi replies, real agent.tick."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from identity_fakes import recorded, walking_reader
from test_kalshi_feed import kalshi_router
from test_tick import NOW, _build
from walking_feeds import use_recorded_prism_reads

from mercatrix.domain import Decision, MarketView, RuleRead, Usd
from mercatrix.feeds import hub as feeds_hub
from mercatrix.feeds.kalshi import KalshiFeed
from mercatrix.identity import rules as rules_mod
from mercatrix.identity.rules import RuleBook, SpendMeter
from mercatrix.policy import Policy
from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET


def _kalshi_market():  # type: ignore[no-untyped-def]
    (km,) = KalshiFeed(httpx.Client(transport=httpx.MockTransport(kalshi_router)), 5.0).markets()
    return km


def _walking_decisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kalshi_read: RuleRead | None) -> list[Decision]:
    use_recorded_prism_reads(monkeypatch)
    real_make = feeds_hub.make_feeds
    monkeypatch.setattr(feeds_hub, "make_feeds",
                        lambda p, rt: real_make(p, rt, transport=httpx.MockTransport(kalshi_router)))
    reader = walking_reader()
    if kalshi_read is not None:
        km = _kalshi_market()
        reader.extra[(km.title, km.rules_text)] = kalshi_read
    monkeypatch.setattr(rules_mod, "make_rule_book",
                        lambda p, secrets, store, record_texts: RuleBook(
                            reader, SpendMeter(store, "agent", Usd(4.0)), store, record_texts, max_gap_h=p.max_gap_h))
    ag = _build(tmp_path)
    decided: list[Decision] = []
    real = ag.strategy.decide

    def spy(v: MarketView, p: Policy) -> list[Decision]:
        out = real(v, p)
        decided.extend(out)
        return out

    monkeypatch.setattr(ag.strategy, "decide", spy)
    monkeypatch.setattr(ag.read, "get_markets", lambda: [WALKING_PRISM_MARKET])
    ag.tick(NOW)
    return [d for d in decided if d.market == WALKING_MARKET]


def test_kalshi_llm_fail_btc_still_quotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """(a) The read of Kalshi's rule text fails (llm_fail): the BTC market is not Fed and quotes."""
    out = _walking_decisions(tmp_path, monkeypatch, None)
    assert [d.code for d in out if d.code == "fed_side_unproven"] == []
    assert [d.kind.value for d in out] == ["quote"]


def test_kalshi_read_gate_fail_btc_still_quotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                no_network: None) -> None:
    """(b) The Kalshi read fails the code gate (quotes not in the text): BTC quotes."""
    bad = recorded("kalshi_fed_h0").model_copy(update={"evidence_quotes": ["not in the text at all", "nor this one"]})
    out = _walking_decisions(tmp_path, monkeypatch, bad)
    assert [d.code for d in out if d.code == "fed_side_unproven"] == []
    assert [d.kind.value for d in out] == ["quote"]


def test_kalshi_valid_read_btc_still_quotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """(c) A valid Kalshi read (a Fed read, DIFFERENT from the BTC market): BTC quotes."""
    km = _kalshi_market()
    good = recorded("kalshi_fed_h0").model_copy(update={"evidence_quotes": [km.title, km.rules_text]})
    out = _walking_decisions(tmp_path, monkeypatch, good)
    assert [d.code for d in out if d.code == "fed_side_unproven"] == []
    assert [d.kind.value for d in out] == ["quote"]
