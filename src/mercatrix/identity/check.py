"""identity_check, ref_requests, refuse_code. Lane 2, ticket 8.

identity_check reads the Prism market's rules once, filters the reference markets in code (so a
feed with hundreds of options costs at most a few reads), reads each candidate's rules once
(cached), and gives a Match class per reference with `classify`. A Price model reference is
ADJUSTABLE by rule, with no ref-side read (GLOSSARY, R118).

Result conventions (for the pricer and strategy):
- A SAME/ADJUSTABLE result with a `ref` is a usable reference.
- A DIFFERENT result with a `ref` is a Rejected reference; `reasons[0]` is its clause, or a code
  (`read_gate`, `llm_fail`, `llm_cap`, `no_llm_key`) followed by the details.
- A result with `ref=None` means the market cannot be checked: `reasons[0]` is the Refuse code
  (`no_llm_key`, `llm_cap`, `llm_fail`, `read_gate`, `no_reference`). It is then the only result.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from mercatrix.domain import (
    IdentityResult,
    MatchClass,
    PrismMarket,
    ReadResult,
    RefKey,
    RefMarket,
    RefRequest,
    RuleRead,
)
from mercatrix.feeds.keys import dated_key, key_text, record_ref, strike_text
from mercatrix.identity.rules import PERIOD_RE, RuleBook, classify
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.store import Store

MAX_REFS_PER_VENUE = 3  # strike-listed venues (Deribit): read at most the 3 nearest expiries [I]
READ_GATE = "read_gate"
NO_REFERENCE = "no_reference"
REJECTED_REFERENCE = "rejected_reference"

# The venue API date sent beside the rule text (R55), by venue.
_META_FIELD = {
    "prism": "closes_at",
    "polymarket": "endDate",
    "kalshi": "close_time",
    "deribit": "expiration_timestamp",
}
_USABLE = (MatchClass.SAME, MatchClass.ADJUSTABLE)
_POINT = ("single_reading", "average_window")


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _failure(rr: ReadResult) -> tuple[str, ...] | None:
    """None for a usable read; else (code, details...)."""
    if rr.read is None:
        return rr.problems or ("llm_fail",)
    if rr.problems:
        return (READ_GATE, *rr.problems)
    return None


def _candidates(v: RuleRead, refs: Sequence[RefMarket], max_gap_h: float) -> list[RefMarket]:
    """Code filter before any ref-side read."""
    vt = _ts(v.observation_time_utc)
    listed: list[RefMarket] = []
    strike_listed: dict[str, list[tuple[float, RefMarket]]] = {}
    for r in refs:
        if r.is_mirror:
            continue
        if r.venue.startswith("price_model:"):
            if (r.venue.split(":", 1)[1] == v.underlying and v.threshold is not None and v.threshold > 0
                    and vt is not None and v.observation in _POINT and v.comparison in ("ge", "gt")):
                listed.append(r)
            continue
        if r.key.strike_or_bucket is None:
            listed.append(r)  # a short listed set (Gamma, Kalshi): read; underlying checked after the read
            continue
        # strike-listed venue (Deribit options: hundreds of markets)
        try:
            strike = float(r.key.strike_or_bucket)
        except ValueError:
            continue
        if v.threshold is None or vt is None or r.close_time is None or v.comparison not in ("ge", "gt"):
            continue
        if abs(strike - v.threshold) > 1e-4 * max(abs(strike), abs(v.threshold)):
            continue
        gap_h = abs((r.close_time - vt).total_seconds()) / 3600
        if gap_h > max_gap_h:
            continue
        if r.venue == "deribit" and not (r.key.market.startswith(f"{v.underlying}-") and r.key.market.endswith("-C")):
            continue  # the feed prices P(S_T > K): calls on the same underlying only
        strike_listed.setdefault(r.venue, []).append((gap_h, r))
    for rows in strike_listed.values():
        rows.sort(key=lambda gr: (gr[0], gr[1].key.market))
        listed.extend(r for _, r in rows[:MAX_REFS_PER_VENUE])
    return listed


def identity_check(
    m: PrismMarket, refs: Sequence[RefMarket], book: RuleBook, store: Store | None
) -> list[IdentityResult]:
    """Match class per reference for one Prism market. Writes `identity_result` on change (R101)."""
    vr = book.get_or_read(m.title, m.rules_text, {_META_FIELD["prism"]: _iso(m.closes_at)}, "prism", m.market)
    fail = _failure(vr)
    if fail is not None or vr.read is None:
        gate = [IdentityResult(m.market, None, MatchClass.DIFFERENT, fail or ("llm_fail",), vr.read, None,
                               vr.text_hash, None)]
        _log_changes(gate, book, store)
        return gate
    v = vr.read
    target = _target_time(v)
    out: list[IdentityResult] = []
    for ref in _candidates(v, refs, book.max_gap_h):
        if ref.venue.startswith("price_model:") and v.threshold is not None and target is not None:
            # _candidates checked threshold and time; the key carries strike AND target time (B1)
            key = dated_key(RefKey(ref.venue, ref.key.market, strike_text(v.threshold)), target)
            out.append(IdentityResult(
                m.market, key, MatchClass.ADJUSTABLE,
                ("price model: spot feed and EWMA volatility, ADJUSTABLE by rule",), v, None, vr.text_hash, None,
            ))
            continue
        meta = {_META_FIELD[ref.venue]: _iso(ref.close_time)} if ref.close_time and ref.venue in _META_FIELD else {}
        rr = book.get_or_read(ref.title, ref.rules_text, meta, ref.venue, ref.key)
        rfail = _failure(rr)
        if rfail is not None or rr.read is None:
            out.append(IdentityResult(m.market, ref.key, MatchClass.DIFFERENT, rfail or ("llm_fail",), v, rr.read,
                                      vr.text_hash, rr.text_hash))
            continue
        if rr.read.underlying != v.underlying:
            continue  # a market about something else is not a reference for this one
        cls, why = classify(v, rr.read, book.max_gap_h)
        # a model-priced option depends on the target time: dated key (B1); a listed market's price does not
        key = dated_key(ref.key, target) if ref.venue == "deribit" and target is not None else ref.key
        out.append(IdentityResult(m.market, key, cls, tuple(why), v, rr.read, vr.text_hash, rr.text_hash))
    if not out:
        out = [IdentityResult(m.market, None, MatchClass.DIFFERENT, (NO_REFERENCE,), v, None, vr.text_hash, None)]
    _log_changes(out, book, store)
    return out


def _log_changes(results: Sequence[IdentityResult], book: RuleBook, store: Store | None) -> None:
    if store is None:
        return
    events: list[StoreEvent] = []
    for r in results:
        data: dict[str, object] = {
            "market": str(r.market),
            "ref": key_text(r.ref) if r.ref is not None else "",
            "rr": record_ref(r.ref) if r.ref is not None else None,  # the record `ref` form (R6)
            "match": r.match.value,
            "clause": r.reasons[0] if r.reasons else None,
            "reasons": list(r.reasons),
            "venue_hash": r.venue_hash,
            "ref_hash": r.ref_hash,
        }
        k = (str(data["market"]), str(data["ref"]))
        sig = (data["match"], tuple(r.reasons), r.venue_hash, r.ref_hash)
        if book.last_identity.get(k) == sig:
            continue
        book.last_identity[k] = sig
        events.append(StoreEvent("identity_result", datetime.now(UTC), data))
    if events:
        store.append_many(events)


def _target_time(v: RuleRead) -> datetime | None:
    t = _ts(v.observation_time_utc)
    if t is not None:
        return t
    if v.reference_period:  # decision or statistic: the end of the reference month [I]
        if not PERIOD_RE.fullmatch(v.reference_period):
            return None  # the read gate rejects such a period; never crash here
        y, mo = (int(x) for x in v.reference_period.split("-"))
        return datetime(y + mo // 12, mo % 12 + 1, 1, tzinfo=UTC)
    return None


def ref_requests(results: Sequence[IdentityResult]) -> list[RefRequest]:
    """One RefRequest per SAME/ADJUSTABLE result (R118): strike and target time from the venue read."""
    out: list[RefRequest] = []
    seen: set[RefKey] = set()
    for r in results:
        if r.match not in _USABLE or r.ref is None or r.venue_read is None or r.ref in seen:
            continue
        t = _target_time(r.venue_read)
        if t is None:
            continue
        seen.add(r.ref)
        out.append(RefRequest(key=r.ref, target_time=t, strike=r.venue_read.threshold))
    return out


def refuse_code(results: Sequence[IdentityResult]) -> str | None:
    """None when a usable reference is left (R60). Else the Refuse code for the market."""
    if any(r.match in _USABLE and r.ref is not None for r in results):
        return None
    for r in results:
        if r.ref is None:
            return r.reasons[0] if r.reasons else NO_REFERENCE
    codes = {r.reasons[0] for r in results if r.reasons}
    for c in (READ_GATE, "no_llm_key", "llm_cap", "llm_fail"):
        if c in codes:
            return c
    return REJECTED_REFERENCE if results else NO_REFERENCE
