"""Judge-try. NO order path. Imports: identity, pricer, strategy, feeds, prism_read. Lane 2, ticket 11."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from mercatrix.domain import DecisionKind, MarketId, MatchClass, PlantedId, TryAnswer

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets
    from mercatrix.store import Store

STUB = True


class TryPanel(Protocol):
    def answer(self, market: MarketId | None, planted_id: PlantedId | None, visitor: str) -> TryAnswer: ...


_STUB_ANSWER = TryAnswer(
    match=MatchClass.DIFFERENT, reasons=("stub",), fair=None, u=None,
    would=DecisionKind.REFUSE, cached=True, label="TEST INPUT", diff=None,
)


class StubTryPanel:
    def answer(self, market: MarketId | None, planted_id: PlantedId | None, visitor: str) -> TryAnswer:
        return _STUB_ANSWER


def try_market(market: MarketId | None, planted_id: PlantedId | None, visitor: str) -> TryAnswer:
    return _STUB_ANSWER


def make_trypanel(p: Policy, rt: RuntimeConfig, secrets: Secrets, store: Store) -> TryPanel:
    return StubTryPanel()
