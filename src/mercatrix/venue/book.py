"""BookTracker owns first-seen times of FOREIGN orders (Take's order age). Lane 1, ticket 3."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from mercatrix.domain import Book, BookOrder, IntentId, MarketId

STUB = True


class BookTracker:
    """Writer: agent tick (one call per book read). Stub: remembers nothing."""

    def observe(self, book: Book) -> None:
        return None

    def first_seen(self, intent: IntentId) -> datetime | None:
        return None

    def order_time(self, o: BookOrder) -> tuple[datetime, Literal["uuid7", "first_seen"]] | None:
        return None

    def snapshot(self, market: MarketId, own: frozenset[IntentId]) -> tuple[tuple[BookOrder, datetime], ...]:
        return ()
