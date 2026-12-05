"""Operator commands for builder steps B4 and B6 (R115). Each needs --yes. Lane 1, ticket 3."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mercatrix.domain import IntentId, MarketId, TxId, TxResult, Usd

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets

STUB = True

_REFUSED = TxResult(tx=TxId(""), status="FAILED")


def ops_approve(rt: RuntimeConfig, p: Policy, secrets: Secrets, usd: Usd, yes: bool) -> TxResult:
    """Stub: refuses (no transaction)."""
    return _REFUSED


def ops_canary(
    rt: RuntimeConfig, p: Policy, secrets: Secrets, market: MarketId, yes: bool
) -> tuple[IntentId, TxResult]:
    """Stub: refuses (no order)."""
    return IntentId(""), _REFUSED
