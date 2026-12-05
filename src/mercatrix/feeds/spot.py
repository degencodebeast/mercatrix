"""Spot price reads that feed the Price model. A spot price is not a probability: its own type."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


@dataclass(frozen=True)
class SpotRead:
    price_usd: float
    read_at: datetime  # local time of our read
    venue_ts: datetime | None
    ts_source: Literal["venue", "local"]


class SpotFeed(Protocol):
    def read(self) -> SpotRead: ...  # one network read; raises FeedError on failure
