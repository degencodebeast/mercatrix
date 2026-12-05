"""The one strategy. Pure: no I/O, no clock, no import of prism_orders. Lane 2, ticket 9."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mercatrix.domain import (
    Decision,
    DecisionKind,
    FairPrice,
    MarketView,
    Micros,
    OwnOrder,
    Prob,
    QuotePair,
    Strategy,
    Usd,
)

if TYPE_CHECKING:
    from mercatrix.policy import Policy

STUB = True


class MercatrixStrategy:
    """Stub: Hold every market."""

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        f = v.fair
        return [
            Decision(
                market=v.market.market,
                kind=DecisionKind.HOLD,
                code="stub",
                reason="strategy stub",
                clause=None,
                match=v.identity[0].match if v.identity else None,
                fair=f.fair if f else None,
                u=f.u if f else None,
                delta=None,
                quote=None,
                take=None,
            )
        ]


def half_spread(f: FairPrice, p: Policy, event_add: Prob) -> Prob:
    return p.delta_min


def quote_prices(f: FairPrice, delta: Prob, q: Usd, p: Policy, tick: Micros) -> QuotePair | None:
    return None


def needs_reprice(own: OwnOrder, new_price: Micros, f_now: Prob, delta: Prob, p: Policy, tick: Micros) -> bool:
    return False


def decide_take(v: MarketView, p: Policy) -> Decision | None:
    return None


def make_strategy(p: Policy) -> Strategy:
    return MercatrixStrategy()
