"""The ONLY module that can place or cancel. Imported only by executor (and kit ops). Lane 1, ticket 3."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from mercatrix.domain import (
    IntentId,
    MarketId,
    Micros,
    Shares,
    Side,
    SubmitResult,
    TakeOrder,
)

STUB = True


class PrismOrders(Protocol):
    def login(self) -> None: ...  # challenge sign; JWT in memory only
    def new_intent_id(self, now: datetime) -> IntentId: ...  # UUIDv7 made BEFORE send
    def place(self, intent: IntentId, market: MarketId, side: Side, price: Micros, size: Shares) -> SubmitResult: ...
    def cancel(self, intent: IntentId) -> SubmitResult: ...
    def take(self, order: TakeOrder) -> SubmitResult: ...


class StubPrismOrders:
    """Safe: every send is REJECTED; nothing leaves the process."""

    def login(self) -> None:
        return None

    def new_intent_id(self, now: datetime) -> IntentId:
        return IntentId("00000000-0000-7000-8000-000000000000")

    def place(self, intent: IntentId, market: MarketId, side: Side, price: Micros, size: Shares) -> SubmitResult:
        return SubmitResult(intent=intent, tx=None, status="REJECTED")

    def cancel(self, intent: IntentId) -> SubmitResult:
        return SubmitResult(intent=intent, tx=None, status="REJECTED")

    def take(self, order: TakeOrder) -> SubmitResult:
        return SubmitResult(intent=None, tx=None, status="REJECTED")
