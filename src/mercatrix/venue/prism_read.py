"""Prism public reads only (no auth, no keys). Safe to import anywhere. Lane 1, tickets 1b and 3.

`PrismReadHttp` reads GetMarkets, GetBook and GetUserPortfolio over gRPC-web (prism_wire codec). Book owners
are mapped to 0.0.x form at read time, before any compare (R99). `MarketCache` keeps the market list and its
ticks for `Policy.metadata_refresh` (30 min, R26); the tick and the executor read ticks from it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol

import httpx

from mercatrix.domain import Book, MarketId, Micros, Portfolio, PrismMarket
from mercatrix.venue import prism_wire as w
from mercatrix.venue.endpoints import PRISM_NET
from mercatrix.walking_path import WALKING_PRISM_MARKET

# [I] The UI rounds to 1c between 5c and 95c; the server tick there is unknown (spec 11). One tick for all.
PRISM_TICK = Micros(10_000)
BOOK_DEPTH = 50
MARKETS_PAGE = 100


class PrismRead(Protocol):
    def get_markets(self) -> Sequence[PrismMarket]: ...
    def get_book(self, market: MarketId) -> Book: ...
    def get_portfolio(self, evm_address: str) -> Portfolio: ...


class PrismReadError(RuntimeError):
    """A public read failed. Holds the method and the status only."""


class StubPrismRead:
    """Walking path: one recorded BTC market, an empty book, an empty portfolio."""

    def get_markets(self) -> Sequence[PrismMarket]:
        return [WALKING_PRISM_MARKET]

    def get_book(self, market: MarketId) -> Book:
        return Book(market=market, orders=(), read_at=datetime.now(UTC))

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return Portfolio(open_intents=(), positions={}, read_ok=True)


class PrismReadHttp:
    """The real reads. `http` has base_url = PRISM_BASE_URL (or a MockTransport over FakePrism)."""

    def __init__(
        self,
        http: httpx.Client,
        owner_of: Callable[[str], str] = lambda o: o,
        tick: Micros = PRISM_TICK,
        net: str = PRISM_NET,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = http
        self._owner_of = owner_of
        self.tick = tick
        self.net = net
        self.clock = clock

    def _call(self, path: str, body: bytes) -> bytes:
        try:
            r = self._http.post(path, content=w.frame(body),
                                headers={"content-type": "application/grpc-web+proto", "x-grpc-web": "1"})
        except httpx.HTTPError as e:
            raise PrismReadError(f"{path}: {type(e).__name__}") from None
        if r.status_code != 200:
            raise PrismReadError(f"{path}: HTTP {r.status_code}")
        return r.content

    def get_markets(self) -> Sequence[PrismMarket]:
        out: list[PrismMarket] = []
        offset = 0
        for _ in range(100):
            body = self._call(w.GET_MARKETS, w.encode_markets_request(MARKETS_PAGE, offset))
            try:
                out += w.decode_markets(body, self.tick)
                listed = sum(1 for num, _ in w.fields(w.reply_payload(body)) if num == 1)  # paused ones too
            except w.WireError as e:
                raise PrismReadError(f"GetMarkets: {e}") from None
            if listed < MARKETS_PAGE:
                return out
            offset += MARKETS_PAGE
        return out

    def get_book(self, market: MarketId) -> Book:
        body = self._call(w.GET_BOOK, w.encode_book_request(market, BOOK_DEPTH))
        try:
            return w.decode_book(market, body, self.clock(), owner_of=self._owner_of)
        except w.WireError as e:
            raise PrismReadError(f"GetBook {market}: {e}") from None

    def get_portfolio(self, evm_address: str) -> Portfolio:
        """A failed read is `read_ok=False` (the ledger then counts no missed reads, R18), never an exception."""
        try:
            p = w.decode_portfolio(self._call(w.GET_PORTFOLIO, w.encode_portfolio_request(evm_address, self.net)))
        except (PrismReadError, w.WireError):
            return Portfolio(open_intents=(), positions={}, read_ok=False)
        intents = tuple(
            o.__class__(o.intent, self._owner_of(o.owner), o.side, o.price, o.size, o.filled, o.remaining,
                        o.placed_at)
            for o in p.open_intents
        )
        return Portfolio(open_intents=intents, positions=p.positions, read_ok=True)


class MarketCache:
    """R26: market metadata and ticks cached; refreshed when older than `refresh`. Books and the portfolio pass
    through uncached."""

    def __init__(self, inner: PrismRead, refresh: timedelta, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
                 ) -> None:
        self.inner = inner
        self.refresh = refresh
        self.clock = clock
        self._markets: list[PrismMarket] | None = None
        self._at: datetime | None = None

    def get_markets(self) -> Sequence[PrismMarket]:
        now = self.clock()
        if self._markets is None or self._at is None or now - self._at >= self.refresh:
            self._markets = list(self.inner.get_markets())
            self._at = now
        return list(self._markets)

    def tick(self, market: MarketId) -> Micros | None:
        for m in self.get_markets():
            if m.market == market:
                return m.tick
        return None

    def get_book(self, market: MarketId) -> Book:
        return self.inner.get_book(market)

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return self.inner.get_portfolio(evm_address)
