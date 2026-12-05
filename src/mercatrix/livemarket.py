"""The live market view for the board. Web role: it reads NOTHING outward (no Prism, no feed, no key). Lane 2, ticket 26.

`LiveMarket.snapshot` is built only from the newest /status the agent wrote: `books` (top 10 levels per open market,
from the book the agent's tick already read), `ref_prices` (the newest reference quote per venue, a YES probability on
the same cents axis) and the market's `fair` and `u`. Each source shows the age of the AGENT's read (now minus its
`read_at`). A source older than STALE_S is "stale", with its held value and its age; one never read is "none". Nothing
is recomputed here and nothing is made up.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from mercatrix.domain import MarketId

STATUS_CACHE_S = 1.0  # one shared parsed /status for all visitors: many /live calls make one Store read per second
STALE_S = 30.0  # three ticks of the default 10 s tick: the dashboard's own /status stale limit [I]

_REF_NAMES = {
    "deribit": "Deribit (options)", "polymarket": "Polymarket", "kalshi": "Kalshi",
    "price_model:HBAR": "HBAR price model", "price_model:SAUCE": "SAUCE price model",
}


class UnknownLiveMarket(Exception):
    """The market is not among the open markets of the newest /status."""


def _num(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _when(x: object) -> datetime | None:
    if not isinstance(x, str):
        return None
    try:
        t = datetime.fromisoformat(x)
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _source(name: str, read_at: object, now: datetime) -> dict[str, Any]:
    at = _when(read_at)
    if at is None:
        return {"name": name, "state": "none", "read_age_s": None, "label": "no read yet"}
    age = round(max(0.0, (now - at).total_seconds()), 1)
    if age > STALE_S:
        return {"name": name, "state": "stale", "read_age_s": age, "label": f"stale, last read {age:.0f} s ago"}
    return {"name": name, "state": "ok", "read_age_s": age, "label": f"read {age:.0f} s ago"}


def _levels(rows: object) -> list[list[float]] | None:
    if not isinstance(rows, list):
        return None
    out: list[list[float]] = []
    for r in rows:
        if not (isinstance(r, (list, tuple)) and len(r) == 2 and _num(r[0]) and _num(r[1])):
            return None
        out.append([float(r[0]), float(r[1])])
    return out


class LiveMarket:
    def __init__(self, status: Callable[[], dict[str, object] | None], *,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._status, self._clock = status, clock
        self._held: tuple[datetime, dict[str, object]] | None = None
        self._lock = threading.Lock()

    def _newest(self, now: datetime) -> dict[str, object] | None:
        """The newest /status, read from the Store at most once per STATUS_CACHE_S. A missing status is not kept."""
        with self._lock:
            if self._held is not None and 0 <= (now - self._held[0]).total_seconds() < STATUS_CACHE_S:
                return self._held[1]
            st = self._status()
            self._held = (now, st) if isinstance(st, dict) else None
            return st

    def snapshot(self, market: MarketId) -> dict[str, Any]:
        now = self._clock()
        st = self._newest(now)
        rows = st.get("markets") if isinstance(st, dict) else None
        mine = next((m for m in rows if isinstance(m, dict) and m.get("market") == str(market)), None) \
            if isinstance(rows, list) else None
        if mine is None or st is None:
            raise UnknownLiveMarket(str(market))

        bids: list[list[float]] = []
        asks: list[list[float]] = []
        book_src = _source("Prism order book", None, now)
        books = st.get("books")
        entry = books.get(str(market)) if isinstance(books, dict) else None
        if isinstance(entry, dict):
            b, a = _levels(entry.get("bids")), _levels(entry.get("asks"))
            if b is not None and a is not None:  # a malformed entry shows nothing, not a part
                bids, asks = b, a
                book_src = _source("Prism order book", entry.get("read_at"), now)

        refs: list[dict[str, Any]] = []
        quotes = st.get("ref_prices")
        if isinstance(quotes, dict):
            for venue, q in quotes.items():
                if isinstance(q, dict) and _num(q.get("yes_prob")):
                    refs.append({**_source(_REF_NAMES.get(str(venue), str(venue)), q.get("read_at"), now),
                                 "yes_cents": round(float(q["yes_prob"]) * 100, 1)})
        return {
            "market": str(market),
            "now": now.isoformat(),
            "book": {"bids": bids, "asks": asks, "source": book_src},
            "refs": refs,
            "fair": {"fair": mine.get("fair"), "u": mine.get("u"), "status_at": st.get("at")},
        }
