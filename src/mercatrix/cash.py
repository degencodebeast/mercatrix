"""R100 cash ledger fold and R131 periodic cash check. Lane 1, ticket 4b.

Expected USDC = baseline + deduped adjustments - fill costs - fees (a fill costs shares * price paid; no proceeds:
the agent only buys). The fold reads the Store only, so a restart or a crash cannot lose or double an adjustment.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from mercatrix.domain import MICROS_PER_UNIT, CashLedger, StateChange, Usd, usd_micros
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.risk import RiskGate
    from mercatrix.store import Store
    from mercatrix.venue.chain import Chain


log = logging.getLogger("mercatrix.warning")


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


BLIND_READS = 3  # R131: consecutive failed cash reads that turn on reduce-only
RUN_HOURS = 72.0  # R46: the run length the fee warning plans for [I: the hackathon window]
FEE_EVERY = 100  # R46: messages between fee reads


def warn(store: Store, now: datetime, code: str, detail: str) -> None:
    """A note for the Operator: one `warning` Store event and one WARNING log line (the Operator reads the logs)."""
    store.append(StoreEvent("warning", now, {"code": code, "detail": detail}))
    log.warning("%s: %s", code, detail)


class CashCheck:
    """R131: every `cash_check_every_s` read the mirror-node USDC balance and compare it with the ledger's range.

    First mismatch: reduce-only, an immediate portfolio read and a re-check on the NEXT tick. A second one in a row
    HALTs `balance_mismatch`; so does one larger than `unit_usd` at once. A failed read never HALTs; the third in a
    row turns reduce-only on with a `warning` event. A good matching read clears reduce-only."""

    def __init__(self, p: Policy, store: Store, chain: Chain, risk: RiskGate) -> None:
        self.p, self.store, self.chain, self.risk = p, store, chain, risk
        self._last: datetime | None = None
        self._recheck = False
        self._mismatches = 0
        self._failed = 0
        self._blind_warned = False

    def step(self, now: datetime, portfolio_read: Callable[[], object]) -> list[StateChange]:
        if self._last is None:
            self._last = now  # the first tick starts the clock: preflight just checked the balance
            return []
        if not self._recheck and (now - self._last).total_seconds() < self.p.cash_check_every_s:
            return []
        self._last = now
        try:
            bal = usd_micros(self.chain.usdc_balance())
        except Exception as e:  # noqa: BLE001 - a read failure never HALTs (R131)
            return self._read_failed(now, type(e).__name__)
        self._failed = 0
        self._blind_warned = False
        rng = cash_range(self.store, now, self.p.cash_check_every_s * 2)
        if rng is None:
            return []
        gap = max(rng[0] - bal, bal - rng[1], 0)
        data: dict[str, object] = {"balance": bal / MICROS_PER_UNIT, "low": rng[0] / MICROS_PER_UNIT,
                                   "high": rng[1] / MICROS_PER_UNIT}
        if gap <= usd_micros(self.p.balance_tolerance_usd):
            self._mismatches, self._recheck = 0, False
            self.risk.set_cash_reduce(False)
            self.store.append(StoreEvent("cash_check", now, {**data, "result": "ok"}))
            return []
        self._mismatches += 1
        self.store.append(StoreEvent("cash_check", now, {**data, "result": "mismatch", "n": self._mismatches}))
        detail = (f"balance USD {bal / MICROS_PER_UNIT:.2f} outside the ledger range "
                  f"USD {rng[0] / MICROS_PER_UNIT:.2f} to {rng[1] / MICROS_PER_UNIT:.2f} "
                  f"({self._mismatches} in a row)")
        if gap > usd_micros(self.p.unit_usd) or self._mismatches >= 2:
            self._recheck = False
            c = self.risk.halt("balance_mismatch", detail, now=now)
            return [c] if c is not None else []
        self.risk.set_cash_reduce(True)
        portfolio_read()  # an immediate portfolio read; the next tick's reconcile sees what it shows
        self._recheck = True
        return []

    def _read_failed(self, now: datetime, why: str) -> list[StateChange]:
        self._failed += 1
        self.store.append(StoreEvent("cash_check", now, {"result": "read_failed", "why": why, "n": self._failed}))
        if self._failed >= BLIND_READS:  # `>=`: after a rearm the next failed read turns reduce-only on again
            self.risk.set_cash_reduce(True)
            if not self._blind_warned:
                self._blind_warned = True
                warn(self.store, now, "cash_blind", f"{BLIND_READS} cash reads failed in a row: reduce-only")
        return []


class FeeWatch:
    """R46: after every 100 HCS messages read the real fee per message from the mirror node and warn the Operator
    when the HBAR left will not last the run: fee x (message rate so far) x (hours left of RUN_HOURS) > HBAR."""

    def __init__(self, chain: Chain, topic: str, store: Store, count: Callable[[], int | None]) -> None:
        self.chain, self.topic, self.store, self.count = chain, topic, store, count
        self._start: datetime | None = None
        self._first: int | None = None
        self._next = FEE_EVERY
        self._unknown_warned = False

    def step(self, now: datetime) -> None:
        n = self.count()
        if n is None:
            return
        if self._start is None or self._first is None:
            self._start, self._first = now, n
            return
        sent = n - self._first
        if sent < self._next:
            return
        self._next = (sent // FEE_EVERY + 1) * FEE_EVERY
        try:
            fee = self.chain.fee_per_message_hbar(self.topic, FEE_EVERY)
            hbar = self.chain.hbar_balance()
        except Exception as e:  # noqa: BLE001 - a failed read is a missed check, not a stop
            if not self._unknown_warned:
                self._unknown_warned = True
                warn(self.store, now, "hcs_fee_unknown", f"the HCS fee read failed ({type(e).__name__}): "
                                                          "the HBAR left cannot be checked against the run")
            return
        self._unknown_warned = False
        elapsed_h = max((now - self._start).total_seconds() / 3600.0, 1e-9)
        left_h = max(RUN_HOURS - elapsed_h, 0.0)
        need = fee * (sent / elapsed_h) * left_h
        if need > hbar:
            warn(self.store, now, "hcs_fee", f"fee {fee:g} HBAR per message; about {need:.1f} HBAR needed for the "
                                             f"rest of the run, {hbar:.1f} HBAR left")
