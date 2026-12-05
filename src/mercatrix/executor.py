"""Executor: the ONLY importer of venue.prism_orders. Turns approved Decisions into orders.
Lane 1, ticket 3 (stop, cancel_all_and_wait: ticket 4a)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from mercatrix.domain import CauseTag, Decision, IntentId, SubmitResult
from mercatrix.venue.prism_orders import PrismOrders

if TYPE_CHECKING:
    from mercatrix.hcslog import RecordLog
    from mercatrix.ledger import OrderLedger
    from mercatrix.policy import Policy
    from mercatrix.risk import RiskGate
    from mercatrix.store import Store
    from mercatrix.venue.prism_read import PrismRead

STUB = True


class Executor:
    """Stub: sends nothing."""

    def __init__(
        self,
        orders: PrismOrders,
        read: PrismRead,
        ledger: OrderLedger,
        policy: Policy,
        stop_requested: Callable[[], bool],
    ) -> None:
        self.orders = orders
        self.read = read
        self.ledger = ledger
        self.policy = policy
        self.stop_requested = stop_requested

    def apply(self, d: Decision) -> list[SubmitResult]:
        return []

    def cancel_intents(self, intents: Sequence[IntentId]) -> None:
        return None

    def resend_cancels(self, intents: Sequence[IntentId]) -> None:
        return None

    def login(self) -> None:
        return None


def cancel_all_and_wait(read: PrismRead, ex: Executor, evm_address: str, missed_reads: int, timeout_s: float) -> int:
    """Returns own resting count left. Stub: 0."""
    return 0


def stop(
    risk: RiskGate, read: PrismRead, ex: Executor, log: RecordLog, evm_address: str, cause: CauseTag, detail: str
) -> int:
    """Block-then-sweep. Stub: halts the stub gate, sends nothing, returns 0."""
    risk.halt(cause, detail)
    return 0


def make_executor(p: Policy, orders: PrismOrders, read: PrismRead, ledger: OrderLedger, store: Store) -> Executor:
    return Executor(orders, read, ledger, p, stop_requested=lambda: True)
