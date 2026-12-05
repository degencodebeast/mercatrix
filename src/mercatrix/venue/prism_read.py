"""Prism public reads only (no auth, no keys). Safe to import anywhere. Lane 1, ticket 1b/3."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from mercatrix.domain import Book, MarketId, Portfolio, PrismMarket
from mercatrix.walking_path import WALKING_PRISM_MARKET

STUB = True


class PrismRead(Protocol):
    def get_markets(self) -> Sequence[PrismMarket]: ...
    def get_book(self, market: MarketId) -> Book: ...
    def get_portfolio(self, evm_address: str) -> Portfolio: ...


class StubPrismRead:
    """Walking path: one recorded BTC market, an empty book, an empty portfolio."""

    def get_markets(self) -> Sequence[PrismMarket]:
        return [WALKING_PRISM_MARKET]

    def get_book(self, market: MarketId) -> Book:
        return Book(market=market, orders=(), read_at=datetime.now(UTC))

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return Portfolio(open_intents=(), positions={}, read_ok=True)
