"""Test helper: real feeds over the recorded transport of tests/test_feeds_make.py (no network)."""

from __future__ import annotations

import httpx
import pytest
from test_feeds_make import router as feed_router

from mercatrix.feeds import hub as feeds_hub


def use_recorded_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """agent.build then gets the real FeedHub, reading the recorded Deribit, Chainlink and SaucerSwap fixtures."""
    real_make = feeds_hub.make_feeds
    monkeypatch.setattr(
        feeds_hub, "make_feeds", lambda p, rt: real_make(p, rt, transport=httpx.MockTransport(feed_router))
    )
