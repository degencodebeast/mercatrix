"""RuleBook (LLM cache), SpendMeter, check_read, classify. Lane 2, ticket 8.

The LLM reads ONE rule text into RuleRead (fields are Literal). Code checks the read
(check_read, R57) and code gives the Match class (classify, R58). The model never picks the class.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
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
from mercatrix.feeds.keys import key_text
from mercatrix.llm import worst_case_usd
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.secrets import Secrets
    from mercatrix.store import Store

# A failed call is kept in the Store; the same text is called again only after this long [I].
FAILED_RETRY_AFTER = timedelta(hours=1)

# Problem codes (first element of ReadResult.problems when there is no usable read).
NO_LLM_KEY = "no_llm_key"  # R122
LLM_CAP = "llm_cap"  # SpendMeter bucket full: no call
LLM_FAIL = "llm_fail"  # R56: non-end_turn stop, refusal, schema error, API error

# R57 span rules: a quote must carry content. Calibrated on the recorded P3 reads (shortest real quote:
# 26 chars; fewest words: 2, a "Source: <url>" quote) and the scene texts; no real verdict is lost.
QUOTE_MIN_CHARS = 12
QUOTE_MIN_WORDS = 2

PERIOD_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")  # reference_period: YYYY-MM

DISCRETE_UNDERLYINGS = frozenset({"US_UNEMPLOYMENT_U3"})
_POINT = frozenset({"single_reading", "average_window"})


def normalize(s: str) -> str:
    """Typographic quotes to plain, whitespace runs to one space, trimmed. Case is kept."""
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip()


def cache_key(title: str, text: str, venue_metadata: dict[str, str]) -> TextHash:
    """R59: sha256(normalized rule text + sorted venue metadata). The rule text is the title plus
    the rules, as the reader sees them. Venue and market key are NOT part of the key (R101)."""
    meta = json.dumps(sorted(venue_metadata.items()), separators=(",", ":"))
    return TextHash(hashlib.sha256((normalize(title + "\n\n" + text) + "\n" + meta).encode()).hexdigest())


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    t = datetime.fromisoformat(s)
    return t if t.tzinfo is not None else None


# --- SpendMeter ------------------------------------------------------------------------------


class SpendMeter:
    """Owner of LLM spend for ONE bucket (agent USD 4, try USD 1). A fold over `llm_spend` events,
    so it survives restart and two processes never share a bucket."""

    def __init__(self, store: Store, bucket: Literal["agent", "try"], cap: Usd) -> None:
        self.store = store
        self.bucket = bucket
        self.cap = cap

    def can_spend(self, estimate: Usd) -> bool:
        return self.spent() + estimate <= self.cap

    def record(self, cost: Usd) -> None:
        if cost > 0:
            self.store.append(StoreEvent("llm_spend", datetime.now(UTC), {"bucket": self.bucket, "usd": float(cost)}))

    def spent(self) -> Usd:
        total = 0.0
        for e in self.store.events("llm_spend"):
            usd = e.data.get("usd")
            if e.data.get("bucket") == self.bucket and isinstance(usd, (int, float)):
                total += float(usd)
        return Usd(total)


# --- RuleBook ---------------------------------------------------------------------------------


class RuleBook:
    """Owner of the LLM rule cache (R59; persisted as `rule_read` events: parsed fields and gate
    problems only, no prompt history). Writes `rule_text` (R101) when `record_texts` is True.

    The spend cap is checked against the worst case of the prompt BEFORE the call (gate 08 M2). A failed
    call (no read) is charged and kept in the Store with its time: a restart does not call again, and the
    same text is retried only after FAILED_RETRY_AFTER (gate 08 M3).
    """

    def __init__(
        self,
        reader: RuleReader,
        spend: SpendMeter,
        store: Store,
        record_texts: bool,
        max_gap_h: float = 72.0,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.reader = reader
        self.spend = spend
        self.store = store
        self.record_texts = record_texts
        self.max_gap_h = max_gap_h
        self.clock = clock
        self._cache: dict[TextHash, tuple[RuleRead, tuple[str, ...]]] = {}
        self._failed: dict[TextHash, tuple[datetime, tuple[str, ...]]] = {}
        for e in store.events("rule_read"):
            h = TextHash(str(e.data["h"]))
            problems = tuple(str(x) for x in e.data["problems"])  # type: ignore[attr-defined]
            if e.data["read"] is None:
                self._failed[h] = (e.at, problems)
            else:
                self._failed.pop(h, None)
                self._cache[h] = (RuleRead.model_validate(e.data["read"]), problems)
        self._texts_seen: set[tuple[str, str, str]] = {
            (str(e.data["h"]), str(e.data["venue"]), str(e.data["key"])) for e in store.events("rule_text")
        }
        # identity_check's last result per (market, ref), so identity_result is written on change only
        self.last_identity: dict[tuple[str, str], tuple[object, ...]] = {}
        for e in store.events("identity_result"):
            d = e.data
            self.last_identity[(str(d["market"]), str(d["ref"]))] = _identity_sig(d)

    def forget_failures(self) -> None:
        """Drop the kept failed reads, so the next ask calls the reader again (judge-try: a visitor's retry)."""
        self._failed.clear()

    def get_or_read(
        self,
        title: str,
        text: str,
        venue_metadata: dict[str, str],
        venue: Literal["prism"] | RefVenue,
        key: MarketId | RefKey,
    ) -> ReadResult:
        h = cache_key(title, text, venue_metadata)
        self._record_text(h, title, text, venue_metadata, venue, key)
        hit = self._cache.get(h)
        if hit is not None:
            return ReadResult(text_hash=h, read=hit[0], problems=hit[1], cost_usd=Usd(0.0), stop_reason="cached")
        now = self.clock()
        failed = self._failed.get(h)
        if failed is not None and now - failed[0] < FAILED_RETRY_AFTER:
            return ReadResult(text_hash=h, read=None, problems=failed[1], cost_usd=Usd(0.0), stop_reason="cached")
        if not self.spend.can_spend(worst_case_usd(title, text, venue_metadata)):
            return ReadResult(text_hash=h, read=None, problems=(LLM_CAP,), cost_usd=Usd(0.0), stop_reason=LLM_CAP)
        read, cost, stop = self.reader.read(title, text, venue_metadata)
        self.spend.record(cost)
        if read is None:
            if stop == NO_LLM_KEY:  # no call was made: nothing to keep
                return ReadResult(text_hash=h, read=None, problems=(NO_LLM_KEY,), cost_usd=cost, stop_reason=stop)
            problems_f = (LLM_FAIL, f"stop_reason {stop}")
            self._failed[h] = (now, problems_f)
            self.store.append(StoreEvent("rule_read", now, {"h": h, "read": None, "problems": list(problems_f)}))
            return ReadResult(text_hash=h, read=None, problems=problems_f, cost_usd=cost, stop_reason=stop)
        problems = tuple(check_read(read, title, text))
        self._cache[h] = (read, problems)
        self._failed.pop(h, None)
        self.store.append(StoreEvent(
            "rule_read", now, {"h": h, "read": read.model_dump(mode="json"), "problems": list(problems)}
        ))
        return ReadResult(text_hash=h, read=read, problems=problems, cost_usd=cost, stop_reason=stop)

    def _record_text(
        self, h: TextHash, title: str, text: str, meta: dict[str, str], venue: str, key: MarketId | RefKey
    ) -> None:
        if not self.record_texts:
            return
        k = key_text(key)
        if (h, venue, k) in self._texts_seen:
            return
        self._texts_seen.add((h, venue, k))
        self.store.append(StoreEvent(
            "rule_text", datetime.now(UTC),
            {"h": h, "title": title, "text": text, "meta": dict(meta), "venue": venue, "key": k},
        ))


def _identity_sig(d: dict[str, object]) -> tuple[object, ...]:
    return (d["match"], tuple(d["reasons"]), d["venue_hash"], d["ref_hash"])  # type: ignore[arg-type]


# --- read gate (R57) -----------------------------------------------------------------------------


def check_read(read: RuleRead, title: str, text: str) -> list[str]:
    """Code gate on one read. Any problem means the read is not used (Refuse)."""
    problems: list[str] = []
    if read.text_has_instructions_or_conflict:
        problems.append("model flagged instructions or conflicting rules in the text")
    quotes = read.evidence_quotes
    if len(quotes) < 2:
        problems.append("fewer than 2 evidence quotes")
    hay = normalize(title + "\n" + text).lower()
    seen: set[str] = set()
    for q in quotes:
        nq = normalize(q).lower()
        if len(nq) < QUOTE_MIN_CHARS or len(nq.split()) < QUOTE_MIN_WORDS:
            problems.append(f"quote too short: {q[:60]!r}")
        elif nq not in hay:
            problems.append(f"quote not in text: {q[:60]!r}")
        if nq in seen:
            problems.append(f"quote repeated: {q[:60]!r}")
        seen.add(nq)
    if read.observation_time_utc:
        try:
            if datetime.fromisoformat(read.observation_time_utc).tzinfo is None:
                problems.append("observation_time_utc has no UTC offset")
        except ValueError:
            problems.append("observation_time_utc is not ISO 8601")
    if read.reference_period and not PERIOD_RE.fullmatch(read.reference_period):
        problems.append("reference_period is not YYYY-MM")
    return problems


# --- Identity check classifier (R58) ------------------------------------------------------------


def classify(venue: RuleRead, ref: RuleRead | None, max_gap_h: float) -> tuple[MatchClass, list[str]]:
    """Match class of a Venue read against a Reference read, with the deciding reasons.
    Strict SAME: every field equal. A DIFFERENT result's first reason is its clause."""
    v, r = venue, ref
    if r is None:
        return MatchClass.NO_REFERENCE, ["no Reference venue market; use the Price model"]
    if v.underlying != r.underlying or "OTHER" in (v.underlying, r.underlying):
        return MatchClass.DIFFERENT, [f"underlying {v.underlying} vs {r.underlying}"]
    why: list[str] = []
    if v.observation != r.observation:
        if {v.observation, r.observation} <= _POINT:
            why.append(f"observation {v.observation} vs {r.observation} (basis, add to u)")
        else:
            return MatchClass.DIFFERENT, [f"observation {v.observation} vs {r.observation} (other event)"]
    if v.observation in _POINT:
        tv, tr = _safe_ts(v.observation_time_utc), _safe_ts(r.observation_time_utc)
        if tv is None or tr is None:
            return MatchClass.DIFFERENT, ["observation time missing"]
        gap = abs((tv - tr).total_seconds()) / 3600
        if gap > max_gap_h:
            return MatchClass.DIFFERENT, [f"time gap {gap:.0f} h > {max_gap_h:g} h (uncalibrated prior)"]
        if gap > 0:
            why.append(f"time gap {gap:.1f} h (variance interpolation between expiries)")
    elif v.observation == "any_time_in_period":
        # a touch market's period is its event: another period end is another event (strict, no gap prior)
        tv, tr = _safe_ts(v.observation_time_utc), _safe_ts(r.observation_time_utc)
        if tv is None or tr is None:
            return MatchClass.DIFFERENT, ["period end missing"]
        if tv != tr or v.reference_period != r.reference_period:
            clause = f"period end {v.observation_time_utc} vs {r.observation_time_utc} (other period)"
            return MatchClass.DIFFERENT, [clause]
    elif v.reference_period != r.reference_period:
        return MatchClass.DIFFERENT, [f"reference period {v.reference_period} vs {r.reference_period}"]

    discrete = "one_decimal" in (v.value_precision, r.value_precision) or v.underlying in DISCRETE_UNDERLYINGS
    cv, cr = v.comparison, r.comparison
    if {cv, cr} <= {"change_any", "no_change"}:
        if cv != cr:
            why.append("complement mapping (CHANGE = 1 - NO CHANGE)")
    elif {cv, cr} & {"change_any", "no_change", "other"}:
        return MatchClass.DIFFERENT, [f"comparison {cv} vs {cr}"]
    elif discrete:
        # One-decimal data: "> X" is ">= X + 0.1". Never a small u (builder, P3 Q4).
        if _canon(cv, v.threshold) != _canon(cr, r.threshold):
            return MatchClass.DIFFERENT, [f"discrete {cv} {v.threshold} vs {cr} {r.threshold} (other bracket)"]
        if (cv, v.threshold) != (cr, r.threshold):
            why.append("discrete one-decimal value; strike shift by one step (bracket mapping)")
    else:
        if (cv in ("ge", "gt")) != (cr in ("ge", "gt")):
            return MatchClass.DIFFERENT, [f"comparison {cv} vs {cr} (other side of the strike)"]
        a, b = v.threshold, r.threshold
        if a is None or b is None or abs(a - b) > 1e-4 * max(abs(a), abs(b)):
            return MatchClass.DIFFERENT, [f"threshold {a} vs {b}"]
        if a != b:  # inside the tolerance, but not equal: never strict SAME
            why.append(f"threshold {a} vs {b} (inside 1e-4 tolerance)")
        if cv != cr:
            why.append(f"comparison {cv} vs {cr} (equality, small on continuous data)")

    for f in ("data_source", "quote_currency", "rate_measure", "missing_data_rule", "payoff"):
        if getattr(v, f) != getattr(r, f):
            why.append(f"{f} {getattr(v, f)} vs {getattr(r, f)}")
    return (MatchClass.ADJUSTABLE, why) if why else (MatchClass.SAME, ["all fields equal"])


def _safe_ts(s: str | None) -> datetime | None:
    try:
        return _ts(s)
    except ValueError:
        return None


def _canon(c: str, x: float | None) -> tuple[str, float | None]:
    if x is None:
        return c, None
    if c == "gt":
        return "ge", round(x + 0.1, 1)
    if c == "lt":
        return "le", round(x - 0.1, 1)
    return c, round(x, 1)


def make_rule_book(p: Policy, secrets: Secrets, store: Store, record_texts: bool) -> RuleBook:
    """Agent bucket (USD 4). With no ANTHROPIC_API_KEY every read gives `no_llm_key` (R122)."""
    from mercatrix.llm import make_rule_reader

    return RuleBook(
        make_rule_reader(p, secrets), SpendMeter(store, "agent", p.llm_cap_agent_usd), store, record_texts,
        max_gap_h=p.max_gap_h,
    )
