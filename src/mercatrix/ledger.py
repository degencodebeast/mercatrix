"""OrderLedger: own orders and inventory. Every state change appends to the Store FIRST. Lane 1, ticket 2."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    Book,
    FillEvent,
    IntentId,
    LedgerView,
    MarketId,
    Micros,
    Portfolio,
    Prob,
    Side,
    SubmitResult,
    Usd,
)

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.store import Store

STUB = True


class OrderLedger:
    """Stub: always empty; records nothing."""

    def __init__(self, policy: Policy, store: Store) -> None:
        self.policy = policy
        self.store = store

    def view(self) -> LedgerView:
        return LedgerView(orders=(), inventory={}, repricing={})

    def before_send(
        self,
        intent: IntentId,
        market: MarketId,
        side: Side,
        price: Micros,
        size: Usd,
        fair: Prob,
        now: datetime,
        reprice_id: IntentId | None = None,
    ) -> None:
        return None

    def on_submit(self, intent: IntentId, r: SubmitResult, now: datetime) -> None:
        return None

    def before_cancel(self, intent: IntentId, now: datetime, reprice_tag: IntentId | None = None) -> None:
        return None

    def due_resends(self, now: datetime) -> list[IntentId]:
        return []

    def on_resend(self, intent: IntentId, now: datetime) -> bool:
        return False

    def reprice_finished(
        self,
        market: MarketId,
        reprice_id: IntentId,
        outcome: Literal["placed", "gate_drop", "would_cross", "hold", "send_failed"],
        now: datetime,
    ) -> None:
        return None

    def on_cancel_result(self, intent: IntentId, r: SubmitResult, now: datetime) -> MarketId | None:
        return None

    def reconcile(self, books: dict[MarketId, Book], portfolio: Portfolio, now: datetime) -> list[str]:
        return []

    def on_read_failed(self) -> None:
        return None

    def fills(self) -> Sequence[FillEvent]:
        return []


def make_ledger(p: Policy, store: Store) -> OrderLedger:
    return OrderLedger(p, store)
