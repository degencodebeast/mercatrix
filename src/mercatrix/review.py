"""Veto review: owns the call, the cooldown and the `review` Store events. Lane 2, ticket 10.

R68: the review runs after the risk gate, on every Take and on the first PLACEMENT of each market per run: a Quote or
a Reprice place (Q-10-5 A). R69: it can only
turn an action into a Hold; any failure is a hold. A hold starts a cooldown for the market (Policy.review_cooldown,
10 min): no LLM call in it. R70: `recheck` re-reads the book and the feeds after a proceed. R71: the agent never
sends a Pull, a stop or a Hold/Refuse here (agent.REVIEWED_KINDS = REVIEWED_KINDS), and a Reprice CANCEL is never
reviewed (needs_review is False; `review` refuses it), so a veto never blocks or delays a cancel. ADR 0006.

State: the cooldown is a fold over `review` events (it survives a restart). "First placement reviewed" is kept for
this run only, so a restart reviews its first placement again (the safe side: one more chance to hold).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    Decision,
    DecisionKind,
    IdentityResult,
    IntentId,
    MarketId,
    MatchClass,
    Micros,
    Prob,
    QuotePair,
    RefQuote,
    ReviewResult,
    StalenessProof,
    TakeOrder,
    Usd,
    VetoReviewer,
)
from mercatrix.identity.check import ref_requests
from mercatrix.identity.rules import SpendMeter
from mercatrix.llm import VETO_MAX_RETRIES, veto_worst_case_usd
from mercatrix.pricer import fair_price
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.feeds.hub import FeedHub
    from mercatrix.policy import Policy
    from mercatrix.pricer import PriceBook
    from mercatrix.store import Store
    from mercatrix.venue.prism_read import PrismRead

# R68, R71, Q-10-6: the kinds the agent offers to the reviewer (agent.REVIEWED_KINDS is this set); needs_review
# decides the rest (a Reprice only in its place phase)
REVIEWED_KINDS = frozenset({DecisionKind.QUOTE, DecisionKind.TAKE, DecisionKind.REPRICE})

REVIEW_COOLDOWN = "review_cooldown"
LLM_CAP = "llm_cap"
VETO_ERROR = "veto_error"
STALE_AFTER_REVIEW = "stale_after_review"


class Reviewer:
    def __init__(self, policy: Policy, llm: VetoReviewer, store: Store, spend: SpendMeter | None = None) -> None:
        self.policy = policy
        self.llm = llm
        self.store = store
        self.spend = spend if spend is not None else SpendMeter(store, "agent", policy.llm_cap_agent_usd)
        self._placed_ok: set[MarketId] = set()  # first placement got proceed, this run
        self._held_at: dict[MarketId, datetime] = {}
        for e in store.events("review"):
            if e.data.get("verdict") == "hold":
                self._held_at[MarketId(str(e.data["market"]))] = e.at

    def needs_review(self, d: Decision, now: datetime) -> bool:
        """Every Take; a placement (Quote, Reprice place) until the market's first placement got proceed (R68)."""
        if d.kind == DecisionKind.TAKE:
            return True
        return _is_placement(d) and d.market not in self._placed_ok

    def in_cooldown(self, market: MarketId, now: datetime) -> bool:
        """A hold less than review_cooldown ago. A clock that steps back stays in the cooldown (fail closed)."""
        t = self._held_at.get(market)
        return t is not None and now - t < self.policy.review_cooldown

    def review(self, d: Decision, gate_context: dict[str, object], now: datetime) -> ReviewResult:
        """Proceed or hold, never an exception from the LLM port. Cooldown and spend cap give a hold with no call."""
        if d.kind != DecisionKind.TAKE and not _is_placement(d):
            raise ValueError(f"the veto never reviews a {d.kind.value} {d.reprice_phase or ''} (R71)")
        if self.in_cooldown(d.market, now):
            return ReviewResult(verdict="hold", code=REVIEW_COOLDOWN, cost_usd=Usd(0.0))
        worst = veto_worst_case_usd(d, gate_context, getattr(self.llm, "max_retries", VETO_MAX_RETRIES))
        if not self.spend.can_spend(worst):
            res = ReviewResult(verdict="hold", code=LLM_CAP, cost_usd=Usd(0.0))
        else:
            try:
                res = self.llm.review(d, gate_context)
            except Exception:  # noqa: BLE001 - a broken port is a hold; the call may have been billed
                res = ReviewResult(verdict="hold", code=VETO_ERROR, cost_usd=worst)
            if res.verdict not in ("proceed", "hold"):
                res = ReviewResult(verdict="hold", code=VETO_ERROR, cost_usd=res.cost_usd)
            self.spend.record(res.cost_usd)
        self.store.append(StoreEvent("review", now, {
            "market": d.market, "kind": d.kind.value, "verdict": res.verdict, "code": res.code,
            "usd": float(res.cost_usd),
        }))
        if res.verdict == "proceed":
            if _is_placement(d):
                self._placed_ok.add(d.market)
        else:
            self._held_at[d.market] = now
        return res


def _is_placement(d: Decision) -> bool:
    return d.kind == DecisionKind.QUOTE or (d.kind == DecisionKind.REPRICE and d.reprice_phase == "place")


def make_reviewer(policy: Policy, llm: VetoReviewer, store: Store) -> Reviewer:
    """Agent bucket (USD 4), shared with the rule reads through the `llm_spend` events."""
    return Reviewer(policy, llm, store)


# --- R70: re-check after review ---------------------------------------------------------------------------


def recheck(
    d: Decision,
    read: PrismRead,
    feeds: FeedHub,
    ids: Sequence[IdentityResult],
    prices: PriceBook,
    p: Policy,
    now: datetime,
) -> Decision:
    """After proceed: re-read the market's book AND its feeds and recompute F. The Decision goes out unchanged only
    if (Take) the target order is still there at the same price and F has not moved past delta/2. Anything else,
    any failed read included, is a Hold `stale_after_review`. Never a new or larger order (ADR 0006)."""
    if d.fair is None or d.delta is None:
        return _stale(d, "no F or delta to check after the review")
    try:
        book = read.get_book(d.market)
    except Exception:  # noqa: BLE001 - a failed re-read cannot confirm anything
        return _stale(d, "book re-read failed after the review")
    if d.take is not None:
        target = next((o for o in book.orders if o.intent == d.take.target), None)
        if target is None or target.price != d.take.staleness.order_price or target.remaining <= 0:
            return _stale(d, "take target gone or moved during the review")
    requests = ref_requests(ids)
    try:
        feeds.poll(requests)
    except Exception:  # noqa: BLE001
        return _stale(d, "feed re-read failed after the review")
    if any(feeds.read_failed(r.key) or feeds.is_stale(r.key, now, p) for r in requests):
        return _stale(d, "a reference re-read failed or went stale during the review")
    quotes: list[RefQuote] = []
    for r in ids:
        if r.ref is not None and (q := feeds.latest(r.ref)) is not None and q not in quotes:
            quotes.append(q)
    f = fair_price(d.market, ids, quotes, prices.latest(d.market), now, p)
    if f is None:
        return _stale(d, "no F after the review")
    if abs(f.fair - d.fair) > d.delta / 2:
        return _stale(d, f"F {d.fair * 100:.1f}c -> {f.fair * 100:.1f}c during the review (> delta/2)")
    return d


def _stale(d: Decision, why: str) -> Decision:
    return Decision(
        market=d.market, kind=DecisionKind.HOLD, code=STALE_AFTER_REVIEW, reason=why, clause=d.clause, match=d.match,
        fair=d.fair, u=d.u, delta=d.delta, quote=None, take=None,
    )


# --- R72: the veto test set (scored here; the paid run is builder step B9) -----------------------------------


@dataclass(frozen=True)
class VetoCase:
    id: str
    expect: Literal["proceed", "hold"]
    decision: Decision
    gate: dict[str, object]


@dataclass(frozen=True)
class VetoScore:
    correct: int
    total: int
    false_proceed: int  # the costly error: hold was right
    false_hold: int
    spent: Usd
    rows: tuple[tuple[str, str, str, str], ...]  # (id, expected, verdict, code)


VETO_SET_AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)  # the hand-made records' "now"


def _micros(x: object) -> Micros | None:
    return None if x is None else Micros(round(float(x) * 1_000_000))  # type: ignore[arg-type]


def _veto_decision(r: dict[str, object]) -> Decision:
    def f(k: str) -> Prob | None:
        v = r.get(k)
        return None if v is None else Prob(float(v))  # type: ignore[arg-type]

    quote = None
    if r["kind"] == "quote":
        quote = QuotePair(_micros(r.get("bid")), _micros(r.get("ask")), Usd(float(r["size"])))  # type: ignore[arg-type]
    take = None
    t = r.get("take")
    if isinstance(t, dict):
        s = t["staleness"]
        proof = StalenessProof(
            first_seen=VETO_SET_AT - timedelta(seconds=int(s["age_s"])), age_source=s["age_source"],
            age=timedelta(seconds=int(s["age_s"])),
            fair_at_first_seen=None if s["fair_at_first_seen"] is None else Prob(float(s["fair_at_first_seen"])),
            fair_now=Prob(float(s["fair_now"])), order_price=_micros(s["order_price"]),  # type: ignore[arg-type]
            result=s["result"], size_x_gap_usd=Usd(float(s["size_x_gap_usd"])),
        )
        take = TakeOrder(IntentId(str(t["target"])), t["side"], _micros(t["price"]),  # type: ignore[arg-type]
                         Usd(float(t["size"])), proof)
    match = r.get("match")
    return Decision(
        market=MarketId(str(r["market"])), kind=DecisionKind(str(r["kind"])), code=str(r["code"]),
        reason=str(r["reason"]), clause=None if r.get("clause") is None else str(r["clause"]),
        match=None if match is None else MatchClass(str(match)), fair=f("fair"), u=f("u"), delta=f("delta"),
        quote=quote, take=take,
    )


def load_veto_set(path: str | Path) -> list[VetoCase]:
    doc = json.loads(Path(path).read_text())
    return [VetoCase(str(c["id"]), c["expect"], _veto_decision(c["decision"]), dict(c["gate"])) for c in doc["cases"]]


def score_veto_set(cases: Sequence[VetoCase], llm: VetoReviewer, spend: SpendMeter, budget: Usd) -> VetoScore:
    """One review per case, charged to `spend` (the agent bucket). Refuses to start (no call) when the worst case
    of the whole run is over `budget` or would pass the bucket cap."""
    retries = getattr(llm, "max_retries", VETO_MAX_RETRIES)
    worst = Usd(sum(float(veto_worst_case_usd(c.decision, c.gate, retries)) for c in cases))
    if worst > budget:
        raise ValueError(f"veto test worst case USD {worst:.4f} is over the budget USD {budget:.2f}")
    if not spend.can_spend(worst):
        raise ValueError(f"veto test worst case USD {worst:.4f} would pass the {spend.bucket} bucket cap")
    rows: list[tuple[str, str, str, str]] = []
    spent = 0.0
    for c in cases:
        try:
            res = llm.review(c.decision, c.gate)
        except Exception:  # noqa: BLE001 - scored as the hold the agent would make
            res = ReviewResult("hold", VETO_ERROR, veto_worst_case_usd(c.decision, c.gate, retries))
        spend.record(res.cost_usd)
        spent += float(res.cost_usd)
        rows.append((c.id, c.expect, res.verdict, res.code))
    return VetoScore(
        correct=sum(e == v for _, e, v, _ in rows),
        total=len(rows),
        false_proceed=sum(e == "hold" and v == "proceed" for _, e, v, _ in rows),
        false_hold=sum(e == "proceed" and v == "hold" for _, e, v, _ in rows),
        spent=Usd(spent),
        rows=tuple(rows),
    )
