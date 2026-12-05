"""Reference keys (R1, R118): the ONE place that builds and reads the text inside a RefKey. Lane 2.

A model-priced reference (Price model, Deribit option) depends on the Prism market's target time, so
its RefKey carries that time: `HBAR-USD@2026-12-16T18:00Z`. Two Prism markets with the same strike
and other dates then never share one quote. Nobody builds or splits this text by hand.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from mercatrix.domain import MarketId, RefKey

TARGET_SEP = "@"
# Polymarket reference markets (Gamma slugs) that code outside the feed names: the strategy finds the Fed market
# by its reference (R135); scene 3 names the dip-to-60k Rejected reference (R60).
DIP_60K_SLUG = "will-bitcoin-dip-to-60k-in-december-2026"
FED_SLUG = "will-there-be-no-change-in-fed-interest-rates-after-the-december-2026-meeting-20260729232808635"
# Kalshi Fed decision market (R132): event, and the H0 ("Hike of 0bps" = no change) outcome ticker.
KALSHI_FED_EVENT = "KXFEDDECISION-26DEC"
KALSHI_FED_H0 = "KXFEDDECISION-26DEC-H0"
RECORD_REF_HEX = 12  # record `ref`: venue + ":" + 12 hex <= 30 chars (R6 worst case allows 32)


def strike_text(x: float) -> str:
    """The strike in a RefKey: up to 10 significant digits, no trailing zeros (60000, 0.05, 59999.99)."""
    return f"{x:.10g}"


def target_text(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def dated_key(base: RefKey, target: datetime) -> RefKey:
    """The reference key for one target time. `base` is the feed's own key (no target yet)."""
    if TARGET_SEP in base.market:
        raise ValueError("key already carries a target time")
    return RefKey(base.venue, f"{base.market}{TARGET_SEP}{target_text(target)}", base.strike_or_bucket)


def base_market(key: RefKey) -> str:
    """The feed's own market name (Deribit instrument, model market), without the target time."""
    return key.market.split(TARGET_SEP, 1)[0]


def key_text(key: MarketId | RefKey) -> str:
    """Store form of a market key: a Prism market id, or venue|market|strike for a RefKey."""
    if isinstance(key, RefKey):
        return f"{key.venue}|{key.market}|{key.strike_or_bucket or ''}"
    return str(key)


def record_ref(key: RefKey) -> str:
    """The short form in a record's `ref` field: venue + ":" + the first hex of sha256(key_text). The
    full key is in the `identity_result` Store event beside it (field `rr`)."""
    return f"{key.venue}:{hashlib.sha256(key_text(key).encode()).hexdigest()[:RECORD_REF_HEX]}"
