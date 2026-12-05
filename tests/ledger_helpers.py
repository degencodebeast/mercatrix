"""Shared helpers for the ledger tests (ticket 2). Plain values and a temp Store; no network, no FakePrism."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from mercatrix.domain import (
    Book,
    BookOrder,
    IntentId,
    MarketId,
    Micros,
    Portfolio,
    PrismKey,
    Prob,
    Shares,
    Side,
    SubmitResult,
)
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
M = MarketId("m-1")
M2 = MarketId("m-2")
OWNER = "0.0.5005"


def sh(shares: float) -> Shares:
    """Whole shares (test readability) -> integer micro-shares (R129)."""
    return Shares(round(shares * 1_000_000))


def at(s: float) -> datetime:
    return T0 + timedelta(seconds=s)


def new_ledger(path: Path, **policy: object) -> tuple[OrderLedger, SqliteStore]:
    store = SqliteStore(str(path / "ledger.sqlite"))
    return OrderLedger(Policy(mode="PAPER", **policy), store), store  # type: ignore[arg-type]


def place(
    led: OrderLedger,
    intent: str,
    market: MarketId = M,
    side: Side = "BUY_YES",
    price: int = 450_000,
    size: float = 1.0,
    now: datetime = T0,
    rid: str | None = None,
    ack: str | None = "ACCEPTED",
) -> IntentId:
    i = IntentId(intent)
    led.before_send(i, market, side, Micros(price), sh(size), Prob(0.5), now,
                    IntentId(rid) if rid is not None else None)
    if ack is not None:
        led.on_submit(i, SubmitResult(i, None, ack), now)  # type: ignore[arg-type]
    return i


def bo(intent: str, side: Side = "BUY_YES", price: int = 450_000, size: float = 1.0, filled: float = 0.0) -> BookOrder:
    return BookOrder(IntentId(intent), OWNER, side, Micros(price), sh(size), sh(filled), Shares(sh(size) - sh(filled)),
                     None)


def book(market: MarketId, now: datetime, *orders: BookOrder) -> Book:
    return Book(market, tuple(orders), now)


def reconcile(led: OrderLedger, now: datetime, books: dict[MarketId, tuple[BookOrder, ...]],
              open_intents: tuple[BookOrder, ...] = (),
              positions: dict[PrismKey, float] | None = None) -> list[tuple[str, str]]:
    """One good read at `now`: every listed market's book, plus a portfolio read (positions in shares: R128)."""
    snap = {m: Book(m, orders, now) for m, orders in books.items()}
    pos = {k: sh(v) for k, v in (positions or {}).items()}
    return list(led.reconcile(snap, Portfolio(open_intents, pos, True), now))


def yes(market: MarketId = M) -> PrismKey:
    return PrismKey(market, "YES")


def no(market: MarketId = M) -> PrismKey:
    return PrismKey(market, "NO")


def state_of(led: OrderLedger, intent: str) -> object:
    return led.order(IntentId(intent)).state
