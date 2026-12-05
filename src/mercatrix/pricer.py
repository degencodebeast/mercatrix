"""Fair price F and its uncertainty u (R60, R87, R96, R117). Code only. Owner of F, u, sigma_F and the F
history (spec 7.1). Lane 2, ticket 9.

F comes from SAME and ADJUSTABLE references only (a Rejected reference adds nothing). Each quote gets its
own u_i; F is the inverse-variance mean of the quotes (weight 1 / u_i^2). No weight uses depth: Price model
quotes carry `depth_usd` 0.0 (R117), and a CLOB depth says nothing about which reference is right.

u_i = model_u (None adds nothing) + basis term (ADJUSTABLE listed reference) + the age term. The age term
has ONE formula, `_widen`, reached by `u_at_age` (RiskGate.loss_view, R96) and by `fair_price`, so the two
never drift. u of F = the combined u_i + the disagreement between the quotes + the one-source term (R87).

sigma_F is the EWMA of F's own moves per sqrt(second), from the previous F, floored by a prior.
Every pricing constant is a hashed Policy field (R133: sigma_f_floor, u_age_rate_min, sigma_f_half_life_s,
adjustable_basis_u, one_source_u, u_weight_floor) [I: uncalibrated]; this module keeps none. Policy rates are
per sqrt(hour); FairPrice.sigma_f is per sqrt(second).
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    FairPrice,
    IdentityResult,
    MarketId,
    MatchClass,
    Prob,
    RefKey,
    RefQuote,
)
from mercatrix.feeds.keys import record_ref

if TYPE_CHECKING:
    from mercatrix.policy import Policy

SQRT_S_PER_SQRT_H = 60.0  # a rate per sqrt(hour) / 60 = per sqrt(second)
U_MAX = Prob(1.0)
RH_HEX = 8  # rh entry: first 8 hex of a rule-text hash (R130, the R48 short-ref pattern)
REFS_PER_RECORD = 3  # R130: references per record, used first, then rejected; `rn` gives the total
HISTORY_MAX = 20_000  # F values kept per market: about 55 h at a 10 s tick [I]

_USABLE = (MatchClass.SAME, MatchClass.ADJUSTABLE)


def _clip(x: float, lo: float = 0.0, hi: float = U_MAX) -> Prob:
    """Clip to [lo, hi]; NaN gives hi (for u: full uncertainty, never zero)."""
    if math.isnan(x):
        return Prob(hi)
    return Prob(min(hi, max(lo, x)))


def _quote_ok(q: RefQuote) -> bool:
    """A price outside [0, 1] or not finite, or a model_u that is negative or not finite, makes the quote
    unusable: it adds nothing (fail closed), never F = 0 with u = 0."""
    if not (math.isfinite(q.yes_prob) and 0.0 <= q.yes_prob <= 1.0):
        return False
    return q.model_u is None or (math.isfinite(q.model_u) and q.model_u >= 0.0)


def _sigma_floor(p: Policy) -> float:
    return p.sigma_f_floor / SQRT_S_PER_SQRT_H


def _age_raw(u: float, sigma_f: float, age_s: float, p: Policy) -> float:
    """The ONE age-term formula (R117, R96): u grows with sqrt(age), at the rate sigma_F, never below
    u_age_rate_min. Not clipped: the caller decides what a non-finite value means."""
    return u + max(sigma_f, p.u_age_rate_min / SQRT_S_PER_SQRT_H) * math.sqrt(max(age_s, 0.0))


def _widen(u: float, sigma_f: float, age_s: float, p: Policy) -> Prob:
    """u after aging, clipped to [0, 1]; NaN gives 1.0 (full uncertainty, for RiskGate.loss_view)."""
    return _clip(_age_raw(u, sigma_f, age_s, p))


def u_at_age(f: FairPrice, age_s: float, p: Policy) -> Prob:
    """u of F after `age_s` seconds (R117, R96); the lowest rate is Policy.u_age_rate_min (R133)."""
    return _widen(f.u, f.sigma_f, age_s, p)


def _usable_refs(market: MarketId, ids: Sequence[IdentityResult]) -> dict[RefKey, IdentityResult]:
    return {r.ref: r for r in ids if r.market == market and r.match in _USABLE and r.ref is not None}


def _basis_u(r: IdentityResult, p: Policy) -> float:
    """A listed ADJUSTABLE reference adds its basis; a Price model carries its own error in model_u."""
    if r.match == MatchClass.ADJUSTABLE and r.ref is not None and not r.ref.venue.startswith("price_model:"):
        return p.adjustable_basis_u
    return 0.0


def _sigma_f(prev: FairPrice | None, fair: float, now: datetime, p: Policy) -> float:
    """EWMA of (dF)^2 / dt over elapsed time (zero moves count). No previous F: the floor."""
    floor = _sigma_floor(p)
    if prev is None:
        return floor
    dt = (now - prev.at).total_seconds()
    if dt <= 0:
        return max(prev.sigma_f, floor)
    lam = 0.5 ** (dt / p.sigma_f_half_life_s)
    var = lam * prev.sigma_f**2 + (1.0 - lam) * (fair - prev.fair) ** 2 / dt
    return max(math.sqrt(var), floor)


def fair_price(
    market: MarketId,
    ids: Sequence[IdentityResult],
    quotes: Sequence[RefQuote],
    prev: FairPrice | None,
    now: datetime,
    p: Policy,
) -> FairPrice | None:
    """F for one market from the quotes of its SAME/ADJUSTABLE references. None: no usable quote, or any
    non-finite intermediate (M3a: a NaN is never clipped into a bound; a division by zero or an overflow in
    the weights gives no F, never an exception out of the pricer)."""
    try:
        return _fair_price(market, ids, quotes, prev, now, p)
    except ArithmeticError:  # ZeroDivisionError, OverflowError
        return None


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


def _fair_price(
    market: MarketId,
    ids: Sequence[IdentityResult],
    quotes: Sequence[RefQuote],
    prev: FairPrice | None,
    now: datetime,
    p: Policy,
) -> FairPrice | None:
    if prev is not None and not _finite(prev.fair, prev.u, prev.sigma_f):
        prev = None  # a non-finite past F carries nothing forward
    usable = _usable_refs(market, ids)
    used: list[tuple[RefQuote, float]] = []
    seen: set[RefKey] = set()
    prior_sigma = prev.sigma_f if prev is not None else _sigma_floor(p)
    for q in quotes:
        r = usable.get(q.key)
        if r is None or q.key in seen or not _quote_ok(q):
            continue
        seen.add(q.key)
        base = (q.model_u or 0.0) + _basis_u(r, p)
        age_s = (now - q.read_at).total_seconds()
        raw = _age_raw(base, prior_sigma, age_s, p)
        if not _finite(raw):
            return None
        used.append((q, _clip(raw)))
    if not used:
        return None
    weights = [1.0 / max(u_i, p.u_weight_floor) ** 2 for _, u_i in used]
    total = sum(weights)
    if not _finite(*weights, total) or total <= 0.0:
        return None
    if len(used) == 1:
        fair: float = used[0][0].yes_prob  # one source: F is its price exactly (no float round trip)
    else:
        fair = sum(w * q.yes_prob for w, (q, _) in zip(weights, used, strict=True)) / total
    combined = 1.0 / math.sqrt(total) if len(used) > 1 else used[0][1]
    disagreement = max(abs(q.yes_prob - fair) for q, _ in used)
    u = combined + disagreement + (p.one_source_u if len(used) == 1 else 0.0)
    sigma = _sigma_f(prev, fair, now, p)
    if not _finite(fair, u, sigma):
        return None
    return FairPrice(
        market=market,
        fair=_clip(fair, 0.0, 1.0),
        u=_clip(u),
        sigma_f=sigma,
        sources=tuple(q.key for q, _ in used),
        at=now,
    )


FedYes = Literal["CHANGE", "NO_CHANGE"]


def fed_yes_prob(yes_outcome: FedYes, refs: Sequence[RefQuote]) -> Prob | None:
    """R135: the ONE Fed outcome mapping. Each ref is a P(no change) (the Polymarket "no change" YES mid, Kalshi
    H0). P(CHANGE) = 1 - P(no change). Returns the Prism YES price for the label the market statement names as
    YES; None with no finite source. Non-finite refs add nothing; several refs are averaged."""
    ps = [q.yes_prob for q in refs if math.isfinite(q.yes_prob) and 0.0 <= q.yes_prob <= 1.0]
    if not ps:
        return None
    no_change = sum(ps) / len(ps)
    return Prob(no_change if yes_outcome == "NO_CHANGE" else 1.0 - no_change)


def _short_hash(h: str | None) -> str | None:
    return h[:RH_HEX] if h else None


def record_extras(ids: Sequence[IdentityResult], fair: FairPrice | None) -> dict[str, object]:
    """Record fields the Decision type does not hold (records.encode extras, R130):
    - `ref`: the USED references (F's sources), `rj`: the Rejected (DIFFERENT) references, each only as
      feeds.keys.record_ref(key) (R118), at most REFS_PER_RECORD in total, used first;
    - `rn`: the total count of used + rejected references, so a cut is never silent;
    - `rh`: ONE flat list [venue, *ref, *rj] of rule-text hash prefixes (first 8 hex of the full hash, the R48
      pattern); position maps each entry to its reference; null where there is no text (a Price model ref).
      The identity_result event keeps the full hashes (R118), so a reader joins on the prefix;
    - `src1`: True when F has one source (R87).
    Keys with no value are left out."""
    sources = fair.sources if fair is not None else ()
    by_key: dict[RefKey, IdentityResult] = {}
    for r in ids:
        if r.ref is not None and r.ref not in by_key:
            by_key[r.ref] = r
    used = [k for k in dict.fromkeys(sources) if k in by_key]
    rejected = [k for k, r in by_key.items() if r.match == MatchClass.DIFFERENT and k not in sources]
    kept_used = used[:REFS_PER_RECORD]
    kept_rj = rejected[: REFS_PER_RECORD - len(kept_used)]
    out: dict[str, object] = {}
    if kept_used:
        out["ref"] = [record_ref(k) for k in kept_used]
    if kept_rj:
        out["rj"] = [record_ref(k) for k in kept_rj]
    if used or rejected:
        out["rn"] = len(used) + len(rejected)
        venue = next((r.venue_hash for r in ids if r.venue_hash), None)
        out["rh"] = [_short_hash(venue)] + [_short_hash(by_key[k].ref_hash) for k in (*kept_used, *kept_rj)]
    if len(sources) == 1:
        out["src1"] = True
    return out


class PriceBook:
    """Owner of F per market: the latest value and a bounded history (F at a past time, for Take proofs)."""

    def __init__(self, max_len: int = HISTORY_MAX) -> None:
        self._hist: dict[MarketId, deque[FairPrice]] = {}
        self._max_len = max_len

    def update(self, f: FairPrice) -> None:
        """Append F. A wall-clock step back (NTP, VM resume) drops the entries after f.at, so `at()` never
        answers from a time that, on the new clock, has not happened yet."""
        h = self._hist.setdefault(f.market, deque(maxlen=self._max_len))
        while h and h[-1].at >= f.at:
            h.pop()
        h.append(f)

    def latest(self, market: MarketId) -> FairPrice | None:
        h = self._hist.get(market)
        return h[-1] if h else None

    def since(self, market: MarketId) -> datetime | None:
        """Time of the oldest F kept for this market (None: no history)."""
        h = self._hist.get(market)
        return h[0].at if h else None

    def at(self, market: MarketId, t: datetime) -> FairPrice | None:
        """The F in force at time t: the last one at or before t. None before the history starts."""
        h = self._hist.get(market)
        if not h or t < h[0].at:
            return None
        lo, hi = 0, len(h)
        while lo < hi:  # first index with at > t
            mid = (lo + hi) // 2
            if h[mid].at <= t:
                lo = mid + 1
            else:
                hi = mid
        return h[lo - 1]


def make_pricer(p: Policy) -> PriceBook:
    return PriceBook()
