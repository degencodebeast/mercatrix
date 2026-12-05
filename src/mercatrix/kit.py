"""kit CLI: thin; parses arguments, takes the ProcessLock, appends Store requests. Lane 2, ticket 6."""

from __future__ import annotations

from mercatrix.domain import Status, Usd

STUB = True


def init(config_path: str) -> None:
    """Never signs; prints the allowance approve command (B4)."""
    return None


def start(config_path: str, commit_policy: bool = False) -> None:
    return None


def status(config_path: str) -> Status:
    raise NotImplementedError("kit status: ticket 6")


def stop_cli(config_path: str, reason: str) -> None:
    return None


def rearm_cli(config_path: str, operator_ack: str) -> None:
    return None


def cash_adjust_cli(config_path: str, usd: Usd, reason: str) -> None:
    return None
