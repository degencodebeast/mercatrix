"""Obligation metrics: pure over the record log. Lane 1, ticket 5."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from mercatrix.domain import MarketId
from mercatrix.records import DecisionRecord

STUB = True


@dataclass(frozen=True)
class Obligation:
    market: MarketId
    two_sided_uptime_pct: float
    avg_spread_c: float
    quoted_depth_usd: float


def compute(records: Iterable[DecisionRecord], window: tuple[datetime, datetime]) -> list[Obligation]:
    return []
