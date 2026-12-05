"""Fail-closed preflight and the process lock. Lane 1, ticket 4b."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mercatrix.domain import PreflightCheck, PreflightReport

if TYPE_CHECKING:
    from mercatrix.hcslog import RecordLog
    from mercatrix.policy import Policy
    from mercatrix.store import Store
    from mercatrix.venue.chain import Chain
    from mercatrix.venue.signer import AllowlistSigner

STUB = True


class AlreadyRunning(Exception):
    pass


class ProcessLock:
    """Exclusive OS lock (flock) on a lock file next to the Store. Stub: takes no lock."""

    def __init__(self, path: str) -> None:
        self.path = path

    def acquire(self) -> None:
        return None

    def release(self) -> None:
        return None


def preflight(
    p: Policy,
    policy_hash_hex: str,
    policy_path: str,
    chain: Chain,
    log: RecordLog,
    store: Store,
    signer: AllowlistSigner,
    commit_policy: bool = False,
) -> PreflightReport:
    """Stub: one FAIL check (fail closed)."""
    check = PreflightCheck(name="preflight", result="FAIL", detail="stub: preflight not built")
    return PreflightReport(checks=(check,), ok=False)
