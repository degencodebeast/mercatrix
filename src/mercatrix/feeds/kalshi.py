"""Kalshi reference feed (R132): keyless read of the Fed decision market's H0 outcome ("Hike of 0bps" = no change).
Lane 2, ticket 7k.

`/markets?event_ticker=` gives the rule text (`rules_primary`) and close time. `/markets/{ticker}/orderbook` gives YES
bids and NO bids; a NO bid at price x is a YES ask at 1 - x, so the best YES ask comes from the highest NO bid.
Levels are `[price, size]` strings in dollars, ascending; the best level is found by price, never by list order.
The book carries no venue time, so the quote is stamped with the local read time.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from mercatrix.domain import Prob, RefKey, RefMarket, RefQuote, RefRequest, RefVenue, Usd
from mercatrix.feeds._http import parsing, request_json
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.keys import KALSHI_FED_EVENT, KALSHI_FED_H0

KALSHI_URL = "https://api.elections.kalshi.com/trade-api/v2"


def _parse_time(s: object) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _best(levels: object) -> tuple[float, float] | None:
    """The highest-price level as (price, size); None when the side is empty, malformed or its best size is zero.
    One bad level (not a number, out of range, negative size) makes the whole side unusable."""
    if not isinstance(levels, list) or not levels:
        return None
    parsed: list[tuple[float, float]] = []
    try:
        with parsing("kalshi book level"):
            for level in levels:
                price, size = float(level[0]), float(level[1])
                if not (math.isfinite(price) and math.isfinite(size)) or not 0.0 < price < 1.0 or size < 0:
                    return None
                parsed.append((price, size))
    except FeedError:
        return None
    best = max(parsed)
    return best if best[1] > 0 else None


def _mid(book: object, max_spread: float) -> tuple[float, float, float]:
    """(YES mid, depth USD, half spread) from one orderbook reply; raises FeedError on an unusable book."""
    fp = book.get("orderbook_fp") if isinstance(book, dict) else None
    if not isinstance(fp, dict):
        raise FeedError("unexpected book shape")
    bid, no_bid = _best(fp.get("yes_dollars")), _best(fp.get("no_dollars"))
    if bid is None or no_bid is None:
        raise FeedError("one-sided or empty book")
    ask = (1.0 - no_bid[0], no_bid[1])  # YES ask from the best NO bid (R132)
    if bid[0] >= ask[0]:
        raise FeedError("crossed book")
    spread = ask[0] - bid[0]
    if spread > max_spread + 1e-12:
        raise FeedError(f"spread {spread:.3f} > max_ref_spread {max_spread:g}")
    return (bid[0] + ask[0]) / 2, bid[0] * bid[1] + ask[0] * ask[1], spread / 2


class KalshiFeed:
    venue: RefVenue = "kalshi"

    def __init__(
        self,
        client: httpx.Client,
        timeout_s: float,
        event_ticker: str = KALSHI_FED_EVENT,
        ticker: str = KALSHI_FED_H0,
        base_url: str = KALSHI_URL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        metadata_refresh: timedelta = timedelta(minutes=30),
        max_ref_spread: float = 0.10,
    ) -> None:
        self._client = client
        self._timeout_s = timeout_s
        self._event = event_ticker
        self._ticker = ticker
        self._base = base_url
        self._clock = clock
        self._metadata_refresh = metadata_refresh
        self._max_ref_spread = max_ref_spread
        self._market: RefMarket | None = None
        self._market_at: datetime | None = None
        self._book: tuple[float, float, float] | None = None
        self._book_error: str | None = None
        self._read_at: datetime | None = None

    def _read_market(self) -> RefMarket | None:
        body = request_json(self._client, "GET", self._base + "/markets", self._timeout_s,
                            params={"event_ticker": self._event, "limit": "20"})
        rows: Sequence[Any] = body.get("markets", []) if isinstance(body, dict) else []
        row = next((r for r in rows if isinstance(r, dict) and r.get("ticker") == self._ticker), None)
        if row is None or not isinstance(row.get("rules_primary"), str):
            return None  # market gone or no rules: not a reference
        return RefMarket(
            venue="kalshi",
            key=RefKey(venue="kalshi", market=self._ticker, strike_or_bucket=None),
            title=str(row.get("title") or self._ticker),
            rules_text=row["rules_primary"],
            close_time=_parse_time(row.get("close_time")),
            is_mirror=False,
        )

    def _meta(self) -> RefMarket | None:
        now = self._clock()
        if self._market_at is None or now - self._market_at >= self._metadata_refresh:
            try:
                self._market, self._market_at = self._read_market(), now
            except FeedError:
                if self._market_at is None:
                    raise
        return self._market

    def markets(self) -> Sequence[RefMarket]:
        try:
            m = self._meta()
        except FeedError:
            return []
        return [m] if m is not None else []

    def refresh(self) -> None:
        """One orderbook read. A bad book makes the quote unusable; a failed read raises."""
        body = request_json(self._client, "GET", f"{self._base}/markets/{self._ticker}/orderbook", self._timeout_s)
        try:
            with parsing("kalshi orderbook"):
                self._book, self._book_error = _mid(body, self._max_ref_spread), None
        except FeedError as exc:
            self._book, self._book_error = None, str(exc)
        self._read_at = self._clock()

    def quote(self, req: RefRequest) -> RefQuote:
        if req.key.venue != self.venue or req.key.market != self._ticker:
            raise FeedError(f"kalshi: request for {req.key.venue}:{req.key.market}")
        if self._read_at is None:
            raise FeedError("kalshi: no read yet")
        if self._book is None:
            raise FeedError(f"kalshi: no usable price ({self._book_error})")
        mid, depth, half_spread = self._book
        return RefQuote(
            key=req.key,
            yes_prob=Prob(mid),
            depth_usd=Usd(depth),
            read_at=self._read_at,
            venue_ts=None,
            ts_source="local",
            model_u=Prob(half_spread),  # u >= half the spread (R87)
        )
