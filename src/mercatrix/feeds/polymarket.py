"""Polymarket reference feed (R87): keyless Gamma read (rule text + endDate) and the YES mid from
the CLOB book, with its venue time. Lane 2, ticket 8.

Gamma `outcomes` and `clobTokenIds` are JSON strings inside JSON. In a CLOB book, bids ascend and
asks descend, so the best level is the LAST element.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from mercatrix.domain import Prob, RefKey, RefMarket, RefQuote, RefRequest, RefVenue, Usd
from mercatrix.feeds._http import request_json
from mercatrix.feeds.hub import FeedError

GAMMA_URL = "https://gamma-api.polymarket.com"
CLOB_URL = "https://clob.polymarket.com"
DIP_60K_SLUG = "will-bitcoin-dip-to-60k-in-december-2026"
FED_SLUG = "will-there-be-no-change-in-fed-interest-rates-after-the-december-2026-meeting-20260729232808635"
DEFAULT_SLUGS = (DIP_60K_SLUG, FED_SLUG)

# What parsing an untrusted reply can raise. Anything else is a bug and must surface.
PARSE_ERRORS: tuple[type[Exception], ...] = (
    ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, OSError,
)


@contextmanager
def parsing(what: str) -> Iterator[None]:
    """Turn a parse failure of venue data into FeedError, keeping the original error as the cause."""
    try:
        yield
    except PARSE_ERRORS as exc:
        raise FeedError(f"polymarket: bad {what}: {type(exc).__name__}") from exc


@dataclass(frozen=True)
class _GammaMarket:
    ref: RefMarket
    yes_token: str | None


@dataclass(frozen=True)
class _Book:
    mid: float | None
    depth_usd: float
    venue_ts: datetime | None
    error: str | None
    half_spread: float | None = None


def _parse_time(s: object) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _yes_token(row: dict[str, Any]) -> str | None:
    try:
        with parsing("clobTokenIds"):
            outcomes = json.loads(row.get("outcomes") or "[]")
            tokens = json.loads(row.get("clobTokenIds") or "[]")
            if not isinstance(outcomes, list) or not isinstance(tokens, list):
                return None
            i = [str(o).lower() for o in outcomes].index("yes")
            return str(tokens[i])
    except FeedError:
        return None


def _best(levels: object) -> tuple[float, float] | None:
    if not isinstance(levels, list) or not levels:
        return None
    last = levels[-1]
    try:
        with parsing("book level"):
            price, size = float(last["price"]), float(last["size"])
    except FeedError:
        return None
    return (price, size) if 0.0 < price < 1.0 and size > 0 else None


class PolymarketFeed:
    venue: RefVenue = "polymarket"

    def __init__(
        self,
        client: httpx.Client,
        timeout_s: float,
        slugs: Sequence[str] = DEFAULT_SLUGS,
        gamma_url: str = GAMMA_URL,
        clob_url: str = CLOB_URL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        metadata_refresh: timedelta = timedelta(minutes=30),
        max_ref_spread: float = 0.10,
    ) -> None:
        self._client = client
        self._timeout_s = timeout_s
        self._slugs = tuple(slugs)
        self._gamma_url = gamma_url
        self._clob_url = clob_url
        self._clock = clock
        self._metadata_refresh = metadata_refresh
        self._max_ref_spread = max_ref_spread
        self._markets: dict[str, _GammaMarket] | None = None
        self._markets_at: datetime | None = None
        self._books: dict[str, _Book] = {}
        self._read_at: datetime | None = None

    def _read_gamma(self) -> dict[str, _GammaMarket]:
        out: dict[str, _GammaMarket] = {}
        for slug in self._slugs:
            # A closed market (e.g. dip-to-60k) is listed only with closed=true; its rules are still needed.
            row = self._gamma_row(slug, {}) or self._gamma_row(slug, {"closed": "true"})
            if row is None or not isinstance(row.get("description"), str):
                continue  # market gone or no rules: not a reference
            with parsing("Gamma market"):
                out[slug] = self._gamma_market(slug, row)
        return out

    def _gamma_row(self, slug: str, extra: dict[str, str]) -> dict[str, Any] | None:
        body = request_json(self._client, "GET", self._gamma_url + "/markets", self._timeout_s,
                            params={"slug": slug, **extra})
        rows = body if isinstance(body, list) else []
        return next((r for r in rows if isinstance(r, dict) and r.get("slug") == slug), None)

    @staticmethod
    def _gamma_market(slug: str, row: dict[str, Any]) -> _GammaMarket:
        return _GammaMarket(
            ref=RefMarket(
                venue="polymarket",
                key=RefKey(venue="polymarket", market=slug, strike_or_bucket=None),
                title=str(row.get("question") or slug),
                rules_text=row["description"],
                close_time=_parse_time(row.get("endDate")),
                is_mirror=False,
            ),
            yes_token=_yes_token(row),
        )

    def _gamma(self) -> dict[str, _GammaMarket]:
        now = self._clock()
        if self._markets is None or self._markets_at is None or now - self._markets_at >= self._metadata_refresh:
            try:
                self._markets, self._markets_at = self._read_gamma(), now
            except FeedError:
                if self._markets is None:
                    raise
        return self._markets

    def markets(self) -> Sequence[RefMarket]:
        try:
            return [m.ref for m in self._gamma().values()]
        except FeedError:
            return []

    def refresh(self) -> None:
        """One CLOB book read per market with a YES token. A bad book fails that market only."""
        markets = self._gamma()
        books: dict[str, _Book] = {}
        for slug, m in markets.items():
            if m.yes_token is None:
                books[slug] = _Book(None, 0.0, None, "no YES token")
                continue
            try:
                body = request_json(self._client, "GET", self._clob_url + "/book", self._timeout_s,
                                    params={"token_id": m.yes_token})
            except FeedError as exc:
                books[slug] = _Book(None, 0.0, None, str(exc))
                continue
            try:
                with parsing("CLOB book"):
                    books[slug] = self._parse_book(body, self._max_ref_spread)
            except FeedError as exc:
                books[slug] = _Book(None, 0.0, None, str(exc))
        self._books, self._read_at = books, self._clock()

    @staticmethod
    def _parse_book(body: object, max_spread: float) -> _Book:
        if not isinstance(body, dict):
            return _Book(None, 0.0, None, "unexpected book shape")
        ts = body.get("timestamp")
        try:
            with parsing("book timestamp"):
                venue_ts = datetime.fromtimestamp(int(str(ts)) / 1000.0, UTC) if ts is not None else None
        except FeedError as exc:
            return _Book(None, 0.0, None, str(exc))  # no trusted venue time: not a usable quote
        bid, ask = _best(body.get("bids")), _best(body.get("asks"))
        if bid is None or ask is None:
            return _Book(None, 0.0, venue_ts, "one-sided or empty book")
        if bid[0] >= ask[0]:
            return _Book(None, 0.0, venue_ts, "crossed book")
        spread = ask[0] - bid[0]
        if spread > max_spread + 1e-12:
            return _Book(None, 0.0, venue_ts, f"spread {spread:.3f} > max_ref_spread {max_spread:g}")
        return _Book((bid[0] + ask[0]) / 2, bid[0] * bid[1] + ask[0] * ask[1], venue_ts, None, spread / 2)

    def quote(self, req: RefRequest) -> RefQuote:
        if req.key.venue != self.venue:
            raise FeedError(f"polymarket: request for {req.key.venue}")
        if self._read_at is None:
            raise FeedError("polymarket: no read yet")
        book = self._books.get(req.key.market)
        if book is None:
            raise FeedError(f"polymarket: no market {req.key.market}")
        if book.mid is None:
            raise FeedError(f"polymarket: no usable price ({book.error})")
        return RefQuote(
            key=req.key,
            yes_prob=Prob(book.mid),
            depth_usd=Usd(book.depth_usd),
            read_at=self._read_at,
            venue_ts=book.venue_ts,
            ts_source="venue" if book.venue_ts is not None else "local",
            model_u=Prob(book.half_spread) if book.half_spread is not None else None,  # u >= half the spread (R87)
        )
