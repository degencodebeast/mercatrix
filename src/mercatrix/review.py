"""Veto review: owns the call, the cooldown and the `review` Store events. Lane 2, ticket 10."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from mercatrix.domain import (
    Decision,
    DecisionKind,
    IdentityResult,
    MarketId,
    ReviewResult,
    Usd,
    VetoReviewer,
)

if TYPE_CHECKING:
    from mercatrix.feeds.hub import FeedHub
    from mercatrix.policy import Policy
    from mercatrix.pricer import PriceBook
    from mercatrix.store import Store
    from mercatrix.venue.prism_read import PrismRead

STUB = True


class Reviewer:
    """Stub: every Decision needs review; every review holds; every market is in cooldown."""

    def __init__(self, policy: Policy, llm: VetoReviewer, store: Store) -> None:
        self.policy = policy
        self.llm = llm
        self.store = store

    def needs_review(self, d: Decision, now: datetime) -> bool:
        return True

    def in_cooldown(self, market: MarketId, now: datetime) -> bool:
        return True

    def review(self, d: Decision, gate_context: dict[str, object], now: datetime) -> ReviewResult:
        return ReviewResult(verdict="hold", code="stub", cost_usd=Usd(0.0))


def make_reviewer(policy: Policy, llm: VetoReviewer, store: Store) -> Reviewer:
    return Reviewer(policy, llm, store)


def recheck(
    d: Decision,
    read: PrismRead,
    feeds: FeedHub,
    ids: Sequence[IdentityResult],
    prices: PriceBook,
    p: Policy,
    now: datetime,
) -> Decision:
    """Stub: a Hold with code stale_after_review (safe)."""
    return Decision(
        market=d.market, kind=DecisionKind.HOLD, code="stale_after_review", reason="recheck stub",
        clause=None, match=d.match, fair=d.fair, u=d.u, delta=d.delta, quote=None, take=None,
    )
