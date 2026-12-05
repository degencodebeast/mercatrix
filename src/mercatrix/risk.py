"""RiskGate: hard gates outside the strategy. Owner of Trading state, cause, breaker count, take limiter.
Lane 1, ticket 4a (CashLedger fold: ticket 4b)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from mercatrix.domain import (
    CashLedger,
    CauseTag,
    Decision,
    DecisionKind,
    GateVerdict,
    LedgerView,
    LossView,
    MarketId,
    PreflightReport,
    Side,
    StateChange,
    TradingState,
    Usd,
)

if TYPE_CHECKING:
    from mercatrix.feeds.hub import FeedHub
    from mercatrix.policy import Policy
    from mercatrix.pricer import PriceBook
    from mercatrix.store import Store

STUB = True

NEW_ORDER_KINDS = frozenset({DecisionKind.QUOTE, DecisionKind.REPRICE, DecisionKind.TAKE})


class RiskGate:
    """Stub: drops every new-order Decision (Quote, Reprice, Take); keeps Hold, Refuse, Pull."""

    def __init__(self, policy: Policy, store: Store) -> None:
        self.policy = policy
        self.store = store

    def loss_view(self, prices: PriceBook, now: datetime) -> LossView:
        """Session and daily loss, folded from the fills in the Store (R96, ticket 4b). The tick and
        rearm both take the loss from here; no caller passes fills or PnL. Stub: zero loss."""
        return LossView(session_usd=Usd(0.0), daily_usd=Usd(0.0), rebuilt_at=now)

    def state(self) -> tuple[TradingState, CauseTag | None]:
        return TradingState.ACTIVE, None

    def check(
        self, decisions: Sequence[Decision], ledger: LedgerView, feeds: FeedHub, loss: LossView, now: datetime
    ) -> GateVerdict:
        kept = tuple(d for d in decisions if d.kind not in NEW_ORDER_KINDS)
        dropped = tuple(f"stub_drop:{d.market}" for d in decisions if d.kind in NEW_ORDER_KINDS)
        return GateVerdict(approved=kept, fired=dropped)

    def side_resume(self, market: MarketId) -> dict[Side, int]:
        """R134(a), Q-09-6 A: per side, quotable ticks in a row since the last R134 cancel. Ticket 4a keeps the
        counter (updated in check() from the tick's decisions: R134 cancel -> 0, side legal -> +1). Stub: {}."""
        return {}

    def stale_markets(self) -> frozenset[MarketId]:
        return frozenset()

    def reduce_only(self, market: MarketId, ledger: LedgerView) -> bool:
        return True

    def halt(self, cause: CauseTag, detail: str) -> StateChange:
        return StateChange(TradingState.ACTIVE, TradingState.HALTED, cause, "gate", detail, datetime.now(UTC))

    def trip(self, cause: CauseTag, detail: str) -> StateChange:
        return StateChange(TradingState.ACTIVE, TradingState.ACTIVE, cause, "gate", detail, datetime.now(UTC))

    def rearm(self, operator_ack: str, pre: PreflightReport, loss: LossView, own_resting: int) -> StateChange:
        raise RuntimeError("stub RiskGate refuses rearm")

    def record_take(self, market: MarketId, now: datetime) -> None:
        return None


def cash_ledger(store: Store) -> CashLedger | None:
    """None before the first cash_baseline (first start)."""
    return None


def make_risk(p: Policy, store: Store) -> RiskGate:
    return RiskGate(p, store)
