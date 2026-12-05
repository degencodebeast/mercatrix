"""Test helper: real feeds over the recorded transport of tests/test_feeds_make.py (no network), and the
real RuleBook over a fake RuleReader (recorded P3 reads; fake at the LLM port, ticket 8)."""

from __future__ import annotations

import httpx
import pytest
from identity_fakes import walking_reader
from test_feeds_make import router as feed_router

from mercatrix.domain import Usd
from mercatrix.feeds import hub as feeds_hub
from mercatrix.identity import rules as rules_mod
from mercatrix.identity.rules import RuleBook, SpendMeter


def use_recorded_rule_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """agent.build then gets the real RuleBook whose LLM answers from recorded reads (no key, no call)."""
    monkeypatch.setattr(
        rules_mod, "make_rule_book",
        lambda p, secrets, store, record_texts: RuleBook(
            walking_reader(), SpendMeter(store, "agent", Usd(4.0)), store, record_texts, max_gap_h=p.max_gap_h),
    )


def use_recorded_prism_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """PAPER make_venue reads Prism through PAPER_READ_TRANSPORT (live in production, Q-06-2): here a walking-path
    FakePrism over MockTransport, so no test reaches the network."""
    from mercatrix import venue as venue_mod
    from mercatrix.venue.fake import FakePrism
    from mercatrix.venue.prism_read import StubPrismRead

    monkeypatch.setattr(venue_mod, "PAPER_READ_TRANSPORT",
                        lambda: httpx.MockTransport(FakePrism(upstream=StubPrismRead())))


def use_recorded_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """agent.build then gets the real FeedHub, reading the recorded Deribit, Chainlink, SaucerSwap and
    Polymarket fixtures, and reads rules through use_recorded_rule_reads."""
    use_recorded_prism_reads(monkeypatch)
    real_make = feeds_hub.make_feeds
    monkeypatch.setattr(
        feeds_hub, "make_feeds", lambda p, rt: real_make(p, rt, transport=httpx.MockTransport(feed_router))
    )
    use_recorded_rule_reads(monkeypatch)
