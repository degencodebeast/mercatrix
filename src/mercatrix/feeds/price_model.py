"""Price model feed (R117): digital P(S_T > K) = N(d2) from spot and EWMA sigma. Lane 2, ticket 7."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from mercatrix.domain import RefMarket, RefQuote, RefRequest, RefVenue
from mercatrix.feeds.hub import FeedError, ReferenceFeed

STUB = True


class PriceModelFeed:
    venue: RefVenue

    def __init__(self, asset: Literal["HBAR", "SAUCE"], spot: ReferenceFeed) -> None:
        self.venue = "price_model:HBAR" if asset == "HBAR" else "price_model:SAUCE"
        self.asset = asset
        self.spot = spot

    def markets(self) -> Sequence[RefMarket]:
        return []

    def quote(self, req: RefRequest) -> RefQuote:
        raise FeedError("stub price model has no quote")

