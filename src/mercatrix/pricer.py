"""Fair price F and u. Code only. Owner of F history. Lane 2, ticket 9."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from mercatrix.domain import (
    FairPrice,
    IdentityResult,
    MarketId,
    MatchClass,
    Prob,
    RefQuote,
)

if TYPE_CHECKING:
    from mercatrix.policy import Policy

STUB = True
STUB_U = Prob(0.05)  # stub uncertainty [I]


def fair_price(
    market: MarketId, ids: Sequence[IdentityResult], quotes: Sequence[RefQuote], prev: FairPrice | None, now: datetime
) -> FairPrice | None:
    """Stub: F = the first quote whose key a SAME/ADJUSTABLE result names. None -> Refuse."""
    usable = {r.ref for r in ids if r.market == market and r.match in (MatchClass.SAME, MatchClass.ADJUSTABLE)}
    for q in quotes:
        if q.key in usable:
            return FairPrice(market=market, fair=q.yes_prob, u=STUB_U, sigma_f=0.0, sources=(q.key,), at=now)
    return None


def u_at_age(f: FairPrice, age_s: float, p: Policy) -> Prob:
    """u of F after `age_s` seconds (the age term, R117, R96). Ticket 9. Stub: full uncertainty (1.0), so a
    caller never narrows a quote from it."""
    return Prob(1.0)


class PriceBook:
    """Owner of the latest FairPrice per market. Stub: keeps the latest only, no history."""

    def __init__(self) -> None:
        self._latest: dict[MarketId, FairPrice] = {}

    def update(self, f: FairPrice) -> None:
        self._latest[f.market] = f

    def latest(self, market: MarketId) -> FairPrice | None:
        return self._latest.get(market)

    def at(self, market: MarketId, t: datetime) -> FairPrice | None:
        return None


def make_pricer(p: Policy) -> PriceBook:
    return PriceBook()
