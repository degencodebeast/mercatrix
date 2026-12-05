"""FeedHub: owns the latest RefQuote per RefKey. One writer: agent tick. Lane 2, ticket 7."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from mercatrix.domain import RefKey, RefMarket, RefQuote, RefRequest, RefVenue
from mercatrix.walking_path import WALKING_QUOTE, WALKING_REF_MARKET

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig

STUB = True


class FeedError(Exception):
    """A failed reference read; counts as stale."""


class ReferenceFeed(Protocol):
    venue: RefVenue

    def markets(self) -> Sequence[RefMarket]: ...
    def quote(self, req: RefRequest) -> RefQuote: ...  # raises FeedError on failure


class FeedHub:
    """Stub: one recorded Deribit quote for the walking-path key; poll reads nothing."""

    def __init__(self, feeds: Sequence[ReferenceFeed]) -> None:
        self._feeds = tuple(feeds)

    def markets(self) -> Sequence[RefMarket]:
        return [WALKING_REF_MARKET]

    def poll(self, needed: Iterable[RefRequest]) -> None:
        return None

    def latest(self, key: RefKey) -> RefQuote | None:
        return WALKING_QUOTE if key == WALKING_QUOTE.key else None

    def is_stale(self, key: RefKey, now: datetime, p: Policy) -> bool:
        return True  # safe: a stub quote never counts as fresh


def make_feeds(p: Policy, rt: RuntimeConfig) -> FeedHub:
    return FeedHub([])
