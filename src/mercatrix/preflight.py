"""Fail-closed preflight (R37) and the process lock (R43). Lane 1, ticket 4b.

Every check is PASS or FAIL, never UNKNOWN: a read error or a parse error is a FAIL. `preflight` only reads. The
caller (agent.preflight_gate) records the HALTED `preflight_fail` state_change and exits non-zero.
"""

from __future__ import annotations

import fcntl
import math
import os
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING

from mercatrix import cash as cash_mod
from mercatrix.domain import PreflightCheck, PreflightReport, Usd, usd_micros
from mercatrix.policy import policy_file_writable
from mercatrix.secrets import SecretsMissing, load_secrets
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.hcslog import RecordLog
    from mercatrix.policy import Policy
    from mercatrix.store import Store
    from mercatrix.venue.chain import Chain
    from mercatrix.venue.signer import AllowlistSigner


class AlreadyRunning(Exception):
    pass


class ProcessLock:
    """Exclusive OS lock (flock) on a lock file next to the Store. The OS drops it when the process ends."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> None:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise AlreadyRunning(f"another instance holds {self.path}") from None
        self._fd = fd

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)  # closing the descriptor drops the flock
            self._fd = None


def _check(name: str, fn: Callable[[], str | None]) -> PreflightCheck:
    """fn returns None for PASS (or a PASS note) ... a str starting with 'FAIL:' is a FAIL; any exception is a FAIL."""
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001 - every error is a FAIL (E3); the text names the type only
        return PreflightCheck(name, "FAIL", f"{type(e).__name__}")
    if r is not None and r.startswith("FAIL:"):
        return PreflightCheck(name, "FAIL", r[5:].strip())
    return PreflightCheck(name, "PASS", r or "")


def _store_empty(store: Store) -> bool:
    return not any(True for e in store.events("cash_baseline")) and not any(True for e in store.events("state_change"))


def preflight(
    p: Policy,
    policy_hash_hex: str,
    policy_path: str,
    chain: Chain,
    log: RecordLog,
    store: Store,
    signer: AllowlistSigner,
    commit_policy: bool = False,
    now: datetime | None = None,
) -> PreflightReport:
    def secrets() -> str | None:
        try:
            load_secrets("agent", p.mode)
        except SecretsMissing as e:
            return f"FAIL: {e}"
        return None

    def key() -> str | None:
        if p.mode != "LIVE":
            return "PAPER: no key"
        if getattr(log, "ens", None) is not None and chain.key_type() != "ECDSA_SECP256K1":
            return "FAIL: an ENS name is set but the trading account key is not ECDSA_SECP256K1 (R136)"
        signer.public_key()  # parses the key; the type comes from the mirror node
        return None

    def hbar() -> str | None:
        h = chain.hbar_balance()
        return None if math.isfinite(h) and h >= p.hbar_fee_budget else f"FAIL: HBAR {h:g} < fee budget {p.hbar_fee_budget:g}"

    def usdc() -> str | None:
        b = chain.usdc_balance()
        return None if math.isfinite(b) and b >= 0 else "FAIL: USDC balance unreadable"

    def allowance() -> str | None:
        a = chain.usdc_allowance()
        ok = math.isfinite(a) and usd_micros(a) <= usd_micros(p.capital_cap_usd)
        return None if ok else f"FAIL: allowance {a:g} above cap {p.capital_cap_usd:g}"

    def policy_hash() -> str | None:
        latest = log.latest_config_hash()
        if (err := log.read_error()) is not None:
            return f"FAIL: {err}: the config hash is unknown (R37)"
        if latest is None or latest == policy_hash_hex or commit_policy:
            return None
        return "FAIL: Policy hash differs from the latest config record (start --commit-policy)"

    def policy_file() -> str | None:
        return "FAIL: Policy file is writable (R3)" if policy_file_writable(policy_path) else None

    def cash() -> str | None:
        led = cash_mod.cash_ledger(store)
        if led is None:
            return "first start: no baseline yet"
        bal = usd_micros(chain.usdc_balance())
        rng = cash_mod.cash_range(store, now or datetime.now().astimezone(), p.cash_check_every_s * 2)
        assert rng is not None
        gap = max(rng[0] - bal, bal - rng[1], 0)
        if gap > usd_micros(p.balance_tolerance_usd):
            return f"FAIL: ledger {rng[0] / 1e6:.2f} vs balance {bal / 1e6:.2f}"
        return None

    def store_format() -> str | None:
        for k in ("state_change", "cash_baseline"):
            list(store.events(k))
        return None

    def store_missing() -> str | None:
        if (err := log.read_error()) is not None:
            return f"FAIL: {err}: the topic is unknown (R37)"
        if _store_empty(store) and log.last_sequence() is not None:
            return "FAIL: the Store is empty but the topic is not (store_missing)"
        return None

    checks = [
        _check("secrets", secrets), _check("key", key), _check("hbar", hbar), _check("usdc_balance", usdc),
        _check("allowance", allowance), _check("policy_hash", policy_hash), _check("policy_file", policy_file),
        _check("cash_ledger", cash), _check("store_format", store_format), _check("store_missing", store_missing),
    ]
    return PreflightReport(checks=tuple(checks), ok=all(c.result == "PASS" for c in checks))


def ensure_baseline(store: Store, chain: Chain, now: datetime) -> bool:
    """R100: the `cash_baseline` event, once, at the first start, from the mirror-node USDC balance."""
    if any(True for _ in store.events("cash_baseline")):
        return False
    store.append(StoreEvent("cash_baseline", now, {"usdc": float(Usd(chain.usdc_balance()))}))
    return True


