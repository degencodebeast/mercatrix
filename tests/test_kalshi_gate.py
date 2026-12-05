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


class _KalshiFullBucketBook(RuleBook):
    """A RuleBook whose bucket is full for the Kalshi ref text only: every other read has room."""

    def get_or_read(self, title, text, venue_metadata, *args, **kw):  # type: ignore[no-untyped-def]
        if args and args[0] == "kalshi":
            real, self.spend = self.spend, SpendMeter(self.store, "agent", Usd(0.0))
            try:
                return super().get_or_read(title, text, venue_metadata, *args, **kw)
            finally:
                self.spend = real
        return super().get_or_read(title, text, venue_metadata, *args, **kw)


def _walking_decisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kalshi_read: RuleRead | None, *,
                       drop_kalshi: bool = False, seen: list[MarketView] | None = None,
                       cap_kalshi: bool = False) -> list[Decision]:
    use_recorded_prism_reads(monkeypatch)
    real_make = feeds_hub.make_feeds
    monkeypatch.setattr(feeds_hub, "make_feeds",
                        lambda p, rt: real_make(p, rt, transport=httpx.MockTransport(kalshi_router)))
    reader = walking_reader()
    km = _kalshi_market()
    if drop_kalshi:
        del reader.extra[(km.title, km.rules_text)]  # the fake then answers (None, "schema_error"): llm_fail
    elif kalshi_read is not None:
        reader.extra[(km.title, km.rules_text)] = kalshi_read

    def make_book(p, secrets, store, record_texts):  # type: ignore[no-untyped-def]
        book = _KalshiFullBucketBook if cap_kalshi else RuleBook
        return book(reader, SpendMeter(store, "agent", Usd(4.0)), store, record_texts, max_gap_h=p.max_gap_h)

    monkeypatch.setattr(rules_mod, "make_rule_book", make_book)
    ag = _build(tmp_path)
    decided: list[Decision] = []
    real = ag.strategy.decide

    def spy(v: MarketView, p: Policy) -> list[Decision]:
        out = real(v, p)
        decided.extend(out)
        if seen is not None:
            seen.append(v)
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


def _kalshi_codes(seen: list[MarketView]) -> list[str]:
    """The first reason of every Kalshi identity result the walking market had at its decide() call."""
    return [r.reasons[0] for v in seen for r in v.identity if r.ref is not None and r.ref.venue == "kalshi"]


def test_kalshi_read_llm_fail_reaches_llm_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               no_network: None) -> None:
    """F-07k-1 (a): the Kalshi read really fails (the reader has no answer for the Kalshi text): the Kalshi result
    is DIFFERENT with code llm_fail, separate from read_gate; BTC still quotes."""
    seen: list[MarketView] = []
    out = _walking_decisions(tmp_path, monkeypatch, None, drop_kalshi=True, seen=seen)
    assert _kalshi_codes(seen) == ["llm_fail"]
    assert [d.code for d in out if d.code == "fed_side_unproven"] == []
    assert [d.kind.value for d in out] == ["quote"]


def test_kalshi_read_llm_cap_btc_still_quotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              no_network: None) -> None:
    """F-07k-1: the bucket is full for the Kalshi read (llm_cap): the Kalshi result is DIFFERENT; BTC quotes."""
    seen: list[MarketView] = []
    out = _walking_decisions(tmp_path, monkeypatch, None, cap_kalshi=True, seen=seen)
    assert _kalshi_codes(seen) == ["llm_cap"]
    assert [d.code for d in out if d.code == "fed_side_unproven"] == []
    assert [d.kind.value for d in out] == ["quote"]
