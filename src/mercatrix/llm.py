"""The one Anthropic adapter: RuleReader and VetoReviewer. Lane 2, tickets 8 and 10."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mercatrix.domain import Decision, ReviewResult, RuleRead, Usd, VetoReviewer

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.secrets import Secrets
    from mercatrix.store import Store

STUB = True


class StubRuleReader:
    """No LLM call: every read fails closed (None -> Refuse)."""

    def read(self, title: str, text: str, venue_metadata: dict[str, str]) -> tuple[RuleRead | None, Usd, str]:
        return None, Usd(0.0), "stub"


class StubVetoReviewer:
    """Fail closed: always hold, no LLM call."""

    def review(self, d: Decision, gate_context: dict[str, object]) -> ReviewResult:
        return ReviewResult(verdict="hold", code="stub", cost_usd=Usd(0.0))


def make_veto_llm(p: Policy, secrets: Secrets, store: Store) -> VetoReviewer:
    return StubVetoReviewer()
