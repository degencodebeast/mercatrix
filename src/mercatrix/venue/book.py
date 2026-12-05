"""BookTracker owns first-seen times of FOREIGN orders (Take's order age, R28, R108). Lane 1, ticket 3.

Writer: the agent tick, one `observe` per book read. Nothing survives a restart (spec 7.1 state owners).
An order in a book read during the FIRST tick (reads within `start_window` of the first observed read) may have
been placed before we started: its first-seen time is the tracker's start time. A market first read later (a
new or late market) gets the read time, like any order seen later (gate L3). `order_time` prefers the UUIDv7 time of the intent id
(when it parses and is not in the future, R28), else first-seen. Owners arrive in 0.0.x form: PrismReadHttp
maps them through the AccountNormalizer at read time (R99); the tracker maps again when given a normalizer, so
a book from any reader is compared in one form.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from mercatrix.domain import Book, BookOrder, IntentId, MarketId
from mercatrix.venue.prism_wire import uuid7_time


class BookTracker:
    def __init__(
        self,
        start: datetime | None = None,
        owner_of: Callable[[str], str] = lambda o: o,
        start_window: timedelta = timedelta(seconds=10),
    ) -> None:
        self.start = start or datetime.now(UTC)
        self.start_window = start_window  # make_venue passes Policy.tick_s: the first tick's reads
        self._first_read_at: datetime | None = None
        self._owner_of = owner_of
        self._first: dict[IntentId, datetime] = {}
        self._books: dict[MarketId, Book] = {}

    def observe(self, book: Book) -> None:
        if self._first_read_at is None:
            self._first_read_at = book.read_at
        first_tick = book.read_at - self._first_read_at <= self.start_window
        seen_at = self.start if first_tick and book.market not in self._books else book.read_at
        orders = tuple(
            o if self._owner_of(o.owner) == o.owner else BookOrder(
                o.intent, self._owner_of(o.owner), o.side, o.price, o.size, o.filled, o.remaining, o.placed_at)
            for o in book.orders
        )
        for o in orders:
            self._first.setdefault(o.intent, seen_at)
        self._books[book.market] = Book(book.market, orders, book.read_at)

    def first_seen(self, intent: IntentId) -> datetime | None:
        return self._first.get(intent)

    def order_time(self, o: BookOrder, now: datetime | None = None) -> tuple[datetime, Literal["uuid7", "first_seen"]] | None:
        t = uuid7_time(o.intent, now or datetime.now(UTC))
        if t is not None:
            return t, "uuid7"
        seen = self._first.get(o.intent)
        return None if seen is None else (seen, "first_seen")

    def snapshot(self, market: MarketId, own: frozenset[IntentId]) -> tuple[tuple[BookOrder, datetime], ...]:
        """Foreign orders of the latest read of `market` with their order time; own intents excluded."""
        book = self._books.get(market)
        if book is None:
            return ()
        out: list[tuple[BookOrder, datetime]] = []
        for o in book.orders:
            if o.intent in own:
                continue
            t = self.order_time(o, book.read_at)
            if t is not None:
                out.append((o, t[0]))
        return tuple(out)
