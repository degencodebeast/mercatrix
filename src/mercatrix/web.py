"""web: FastAPI read API + the one-way stop endpoint. Lane 2, ticket 11 (GET /records: ticket 1b)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from mercatrix.domain import MarketId, RuleDiff

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.store import Store

STUB = True


def stop_endpoint(secret_header: str) -> Literal["REQUESTED", "DENIED"]:
    """Stub: always DENIED, writes nothing."""
    return "DENIED"


def get_rules(store: Store, market: MarketId) -> list[RuleDiff]:
    return []


def get_records(p: Policy, jsonl_path: str) -> list[dict[str, object]] | None:
    """PAPER only (None -> 404 in LIVE). Stub: None."""
    return None
