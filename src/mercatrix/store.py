"""Store: the persistent bits only. Append-only; current values are folds over events. Lane 1.

Step 1 of ticket 01a: the contract and an in-memory stub. Step 2: the real SQLite Store (R44).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from mercatrix.runtime import RuntimeConfig

STUB = True

EventKind = Literal[
    "state_change", "breaker_trip", "rearm", "fill", "llm_spend", "take", "rule_read", "leave_orders",
    "order_create_pending", "order_ack", "order_cancel_pending", "order_cancel_result",
    "stop_request",  # written by web /stop or CLI stop; applied by the agent
    "rearm_request",  # written by CLI rearm; applied by the agent
    "stale_episode", "review", "status", "rule_text", "identity_result", "cash_baseline",
    "cash_adjust_request", "request_applied", "order_cancel_resend",
]
# stop_request, rearm_request and cash_adjust_request data carry a unique "request_id".
# llm_spend data carries {"bucket": "agent" | "try"}. web writes ONLY stop_request and llm_spend(bucket=try).


@dataclass(frozen=True)
class StoreEvent:
    kind: EventKind
    at: datetime
    data: dict[str, object]  # no secrets, no key text, no JWT


class Store(Protocol):
    """Append-only. No update, no delete."""

    def append(self, e: StoreEvent) -> None: ...  # durable before return
    def append_many(self, es: Sequence[StoreEvent]) -> None: ...  # one transaction, all or none
    def events(self, kind: EventKind, since: datetime | None = None) -> Iterable[StoreEvent]: ...


class MemoryStore:
    """Stub: in-memory, append-only list. Replaced by the SQLite Store in 01a step 2."""

    def __init__(self) -> None:
        self._events: list[StoreEvent] = []

    def append(self, e: StoreEvent) -> None:
        self._events.append(e)

    def append_many(self, es: Sequence[StoreEvent]) -> None:
        self._events.extend(es)

    def events(self, kind: EventKind, since: datetime | None = None) -> Iterable[StoreEvent]:
        return [e for e in self._events if e.kind == kind and (since is None or e.at >= since)]


def make_store(rt: RuntimeConfig) -> Store:
    return MemoryStore()
