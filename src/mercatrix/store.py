"""Store: the persistent bits only. Append-only; current values are folds over events. Lane 1 (R44)."""

from __future__ import annotations

import json
import sqlite3
import typing
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from mercatrix.runtime import RuntimeConfig

BUSY_TIMEOUT_MS = 5000

EventKind = Literal[
    "state_change", "breaker_trip", "rearm", "fill", "llm_spend", "take", "rule_read", "leave_orders",
    "order_create_pending", "order_ack", "order_cancel_pending", "order_cancel_result",
    "stop_request",  # written by web /stop or CLI stop; applied by the agent
    "rearm_request",  # written by CLI rearm; applied by the agent
    "stale_episode", "review", "status", "rule_text", "identity_result", "cash_baseline",
    "cash_adjust_request", "request_applied", "order_cancel_resend",
    "order_final",  # an own order reached CANCELED, FILLED or FAILED (the ledger rebuilds open orders, R128)
    "position_offset",  # R128: written once, at the account's first-ever good portfolio read
    "pool_absorb",  # R128: growth a HALT could not attribute, kept out of every later claim
    "cash_check",  # R131: one periodic cash check: balance, expected range, result (ticket 4b)
    "loss_day",  # R96 (gate 04b F1): L at the first tick of a UTC day; data {day, pnl_micros}
    "warning",  # a note for the Operator (R46 HCS fee warning, R131 blind spot); never a Trading state
]
# stop_request, rearm_request and cash_adjust_request data carry a unique "request_id".
# llm_spend data carries {"bucket": "agent" | "try" | "ask"}. web writes ONLY stop_request and llm_spend(bucket=try or ask).


@dataclass(frozen=True)
class StoreEvent:
    kind: EventKind
    at: datetime
    data: dict[str, object]  # no secrets, no key text, no JWT
    seq: int | None = None  # Store position (row id), set by events(); None on a new event. R104 orders by it.


class Store(Protocol):
    """Append-only. No update, no delete."""

    def append(self, e: StoreEvent) -> None: ...  # durable before return
    def append_many(self, es: Sequence[StoreEvent]) -> None: ...  # one transaction, all or none
    def events(self, kind: EventKind, since: datetime | None = None) -> Iterable[StoreEvent]: ...


_KINDS: frozenset[str] = frozenset(typing.get_args(EventKind))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq  INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    at   TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_kind ON events (kind, seq);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'append-only: UPDATE refused'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'append-only: DELETE refused'); END;
"""


def _at_text(at: datetime) -> str:
    if at.tzinfo is None:
        raise ValueError("StoreEvent.at must be timezone-aware")
    # fixed-width UTC text, so text order is time order (for `since`)
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SqliteStore:
    """R44: stdlib sqlite3, WAL, synchronous=FULL, busy_timeout 5000 ms, one `events` table,
    triggers raise on UPDATE and DELETE. Each write is one IMMEDIATE transaction, committed
    (durable) before return. No update or delete method."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._con = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
        self._con.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        self._con.execute("PRAGMA journal_mode = WAL")
        self._con.execute("PRAGMA synchronous = FULL")
        self._con.executescript(_SCHEMA)

    def _pragma(self, name: str) -> object:
        return self._con.execute(f"PRAGMA {name}").fetchone()[0]

    def append(self, e: StoreEvent) -> None:
        self.append_many([e])

    def append_many(self, es: Sequence[StoreEvent]) -> None:
        """One transaction, all or none. BEGIN IMMEDIATE takes the write lock up front, so a
        second writer waits on busy_timeout instead of failing a lock upgrade."""
        cur = self._con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            for e in es:
                if e.kind not in _KINDS:
                    raise ValueError("unknown Store event kind")
                data = json.dumps(e.data, sort_keys=True, separators=(",", ":"), allow_nan=False)
                cur.execute("INSERT INTO events (kind, at, data) VALUES (?, ?, ?)", (e.kind, _at_text(e.at), data))
            cur.execute("COMMIT")
        except BaseException:
            # also when COMMIT itself fails: leave no open transaction behind
            if self._con.in_transaction:
                cur.execute("ROLLBACK")
            raise

    def events(self, kind: EventKind, since: datetime | None = None) -> Iterable[StoreEvent]:
        """Events of one kind in Store order (seq)."""
        if since is None:
            rows = self._con.execute("SELECT kind, at, data, seq FROM events WHERE kind = ? ORDER BY seq", (kind,))
        else:
            rows = self._con.execute(
                "SELECT kind, at, data, seq FROM events WHERE kind = ? AND at >= ? ORDER BY seq",
                (kind, _at_text(since)),
            )
        return [
            StoreEvent(kind=k, at=datetime.strptime(a, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC), data=json.loads(d),
                       seq=n)
            for k, a, d, n in rows.fetchall()
        ]

    def close(self) -> None:
        self._con.close()


def make_store(rt: RuntimeConfig) -> Store:
    return SqliteStore(rt.store_path)
