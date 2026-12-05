"""R100 cash ledger fold and R131 periodic cash check. Lane 1, ticket 4b.

Expected USDC = baseline + deduped adjustments - fill costs - fees (a fill costs shares * price paid; no proceeds:
the agent only buys). The fold reads the Store only, so a restart or a crash cannot lose or double an adjustment.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from mercatrix.domain import MICROS_PER_UNIT, CashLedger, Usd

if TYPE_CHECKING:
    from mercatrix.store import Store


def _micros(x: object) -> int | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return round(x * MICROS_PER_UNIT)


def _fold(store: Store, now: datetime | None, pending_s: float) -> tuple[int, int, int, int] | None:
    """(baseline, adjustments, spent, spent_pending) in micro-USD; None before the first cash_baseline."""
    base = next(iter(store.events("cash_baseline")), None)
    b = _micros(base.data.get("usdc")) if base is not None else None
    if b is None:
        return None
    adj: dict[str, int] = {}
    for e in store.events("cash_adjust_request"):
        m = _micros(e.data.get("usd"))
        rid = e.data.get("request_id")
        if m is not None and isinstance(rid, str) and rid not in adj:  # deduped by request_id: the first wins
            adj[rid] = m
    spent = pending = 0
    seen: set[str] = set()
    for e in store.events("fill"):
        fid = str(e.data["fill_id"])
        if fid in seen:
            continue
        seen.add(fid)
        shares = int(e.data["shares"])  # type: ignore[call-overload]
        cost = (shares * int(e.data["price"]) + MICROS_PER_UNIT // 2) // MICROS_PER_UNIT  # type: ignore[call-overload]
        cost += round(float(e.data["fee_usd"]) * MICROS_PER_UNIT)  # type: ignore[arg-type]
        spent += cost
        if now is not None and e.at > now - timedelta(seconds=pending_s):
            pending += cost
    return b, sum(adj.values()), spent, pending


def cash_ledger(store: Store) -> CashLedger | None:
    """None before the first cash_baseline (first start)."""
    f = _fold(store, None, 0.0)
    if f is None:
        return None
    b, a, s, _ = f
    return CashLedger(Usd(b / MICROS_PER_UNIT), Usd(a / MICROS_PER_UNIT), Usd((b + a - s) / MICROS_PER_UNIT))


def cash_range(store: Store, now: datetime, pending_s: float) -> tuple[int, int] | None:
    """R131: (expected_settled, expected_with_pending) in micro-USD. A fill is pending until the balance moves, and
    when USDC leaves the wallet for a maker fill is not confirmed [I]; a fill younger than `pending_s` may or may
    not have moved it yet, so the balance is in range anywhere between the two."""
    f = _fold(store, now, pending_s)
    if f is None:
        return None
    b, a, s, pending = f
    low = b + a - s
    return low, low + pending
