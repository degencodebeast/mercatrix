"""Deribit reference feed (R52): every option IV in one public call, N(d2) from the mark IV."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, TypeGuard

import httpx

from mercatrix.domain import Prob, RefKey, RefMarket, RefQuote, RefRequest, RefVenue, Usd
from mercatrix.feeds._http import parsing, request_json
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.keys import base_market
from mercatrix.feeds.model import YEAR_S, digital_prob

BASE_URL = "https://www.deribit.com"
SUMMARY_PATH = "/api/v2/public/get_book_summary_by_currency"
_MONTHS = {m: i for i, m in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), start=1)}


def _parse_name(name: str) -> tuple[str, datetime, str, str]:
    """BTC-18DEC26-60000-C -> (currency, expiry 08:00 UTC, strike text, C or P)."""
    try:
        cur, day_mon_yr, strike, cp = name.split("-")
        day = int(day_mon_yr[:-5])
        month = _MONTHS[day_mon_yr[-5:-2]]
        year = 2000 + int(day_mon_yr[-2:])
        if cp not in ("C", "P"):
            raise ValueError(cp)
        return cur, datetime(year, month, day, 8, 0, tzinfo=UTC), strike, cp
    except (ValueError, KeyError) as exc:
        raise FeedError(f"bad instrument name {name!r}") from exc


def _finite(x: object) -> TypeGuard[int | float]:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class DeribitFeed:
    venue: RefVenue = "deribit"

    def __init__(
        self,
        client: httpx.Client,
        timeout_s: float,
        currency: str = "BTC",
        base_url: str = BASE_URL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._timeout_s = timeout_s
        self._currency = currency
        self._base_url = base_url
        self._clock = clock
        self._rows: dict[str, dict[str, Any]] | None = None
        self._read_at: datetime | None = None

    def refresh(self) -> None:
        body = request_json(
            self._client, "GET", self._base_url + SUMMARY_PATH, self._timeout_s,
            params={"currency": self._currency, "kind": "option"},
        )
        if not isinstance(body, dict) or not isinstance(body.get("result"), list):
            raise FeedError("deribit: unexpected reply shape")
        with parsing("deribit"):
            rows = {r["instrument_name"]: r for r in body["result"]
                    if isinstance(r, dict) and isinstance(r.get("instrument_name"), str)}
        self._rows, self._read_at = rows, self._clock()

    def markets(self) -> Sequence[RefMarket]:
        if self._rows is None:
            try:
                self.refresh()
            except FeedError:
                return []
        out: list[RefMarket] = []
        for name in (self._rows or {}):
            try:
                cur, expiry, strike, cp = _parse_name(name)
            except FeedError:
                continue
            kind = "call" if cp == "C" else "put"
            out.append(RefMarket(
                venue="deribit",
                key=RefKey(venue="deribit", market=name, strike_or_bucket=strike),
                title=f"Deribit {name} (European {kind} option)",
                rules_text=(
                    f"European {kind} option on {cur} with strike {int(strike):,} USD. Expiry: "
                    f"{expiry.day} {expiry:%B %Y} at 08:00 UTC. Delivery price: time-weighted average of the "
                    f"Deribit {cur} index ({cur.lower()}_usd) as measured between 07:30 and 08:00 UTC on the "
                    "expiry date."
                ) if strike.isascii() and strike.isdigit() else name,
                close_time=expiry,
                is_mirror=False,
            ))
        return out

    def quote(self, req: RefRequest) -> RefQuote:
        if self._rows is None or self._read_at is None:
            raise FeedError("deribit: no read yet")
        row = self._rows.get(base_market(req.key))  # the key may carry the Prism target time (B1)
        if row is None:
            raise FeedError(f"deribit: no instrument {req.key.market}")
        iv, spot = row.get("mark_iv"), row.get("underlying_price")
        if not _finite(iv) or not _finite(spot) or iv <= 0 or spot <= 0:
            raise FeedError("deribit: no usable mark_iv or underlying_price")
        with parsing("deribit"):
            strike = req.strike if req.strike is not None else float(req.key.strike_or_bucket or "nan")
            if not strike > 0:
                raise FeedError("deribit: no strike")
            t_years = (req.target_time - self._read_at).total_seconds() / YEAR_S
            ts_ms = row.get("creation_timestamp")
            venue_ts = datetime.fromtimestamp(ts_ms / 1000.0, UTC) if isinstance(ts_ms, (int, float)) else None
            oi = row.get("open_interest")
            if isinstance(oi, (int, float)) and not _finite(oi):
                raise FeedError("deribit: open_interest is not finite")
            depth = float(oi) * float(spot) if isinstance(oi, (int, float)) else 0.0
            return RefQuote(
                key=req.key,
                yes_prob=Prob(digital_prob(float(spot), strike, float(iv) / 100.0, t_years)),
                depth_usd=Usd(depth),
                read_at=self._read_at,
                venue_ts=venue_ts,
                ts_source="venue" if venue_ts is not None else "local",
            )
