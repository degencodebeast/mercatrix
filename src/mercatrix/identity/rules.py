"""RuleBook (LLM cache), SpendMeter, check_read, classify. Lane 2, ticket 8."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    MarketId,
    MatchClass,
    ReadResult,
    RefKey,
    RefVenue,
    RuleRead,
    RuleReader,
    TextHash,
    Usd,
)

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.secrets import Secrets
    from mercatrix.store import Store

STUB = True


class SpendMeter:
    """Owner of LLM spend for ONE bucket. Stub: refuses every spend."""

    def __init__(self, store: Store, bucket: Literal["agent", "try"], cap: Usd) -> None:
        self.store = store
        self.bucket = bucket
        self.cap = cap

    def can_spend(self, estimate: Usd) -> bool:
        return False

    def record(self, cost: Usd) -> None:
        return None

    def spent(self) -> Usd:
        return Usd(0.0)


class RuleBook:
    """Owner of the LLM cache. Stub: no read; every result carries a problem (-> Refuse)."""

    def __init__(self, reader: RuleReader, spend: SpendMeter, store: Store, record_texts: bool) -> None:
        self.reader = reader
        self.spend = spend
        self.store = store
        self.record_texts = record_texts

    def get_or_read(
        self,
        title: str,
        text: str,
        venue_metadata: dict[str, str],
        venue: Literal["prism"] | RefVenue,
        key: MarketId | RefKey,
    ) -> ReadResult:
        h = TextHash(hashlib.sha256(text.encode()).hexdigest())
        return ReadResult(text_hash=h, read=None, problems=("stub",), cost_usd=Usd(0.0), stop_reason="stub")


def check_read(read: RuleRead, title: str, text: str) -> list[str]:
    return ["stub"]


def classify(venue: RuleRead, ref: RuleRead | None, max_gap_h: float) -> tuple[MatchClass, list[str]]:
    return MatchClass.DIFFERENT, ["stub"]


def make_rule_book(p: Policy, secrets: Secrets, store: Store, record_texts: bool) -> RuleBook:
    from mercatrix.llm import StubRuleReader

    return RuleBook(StubRuleReader(), SpendMeter(store, "agent", p.llm_cap_agent_usd), store, record_texts)
