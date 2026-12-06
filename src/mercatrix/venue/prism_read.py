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
from mercatrix.venue.refusal import VenueRefusal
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


# [H] GetMarketById is not here: its service name was never recorded, and nothing calls it (gate 06 F7).
READ_PATHS: frozenset[str] = frozenset({w.GET_BOOK, w.GET_MARKETS, w.GET_PORTFOLIO})


class PaperReadRefused(RuntimeError):
    """PAPER reaches live Prism for these four read methods only (Q-06-2). Names the path; never a secret."""


class ReadOnlyTransport(httpx.BaseTransport):
    """PAPER guard: an allowlist of read paths. Any other path raises before the inner transport sees a request,
    so no order, cancel, challenge or signature request can leave the process in PAPER."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path not in READ_PATHS:
            raise PaperReadRefused(f"PAPER refuses {request.url.path}: reads only")
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


class PaperOverlayRead:
    """Q-06-4, PAPER read side (spec R84): LIVE markets and book rows, with our own FakePrism resting orders laid
    over them. EVERY own-account read comes from `own` (FakePrism): our rows in a book, GetUserPortfolio (so the
    startup cancel-all and the R128 position offset see the paper account), never the live portfolio of the
    account. `would_cross` therefore sees the live book plus our paper orders. No fill is simulated [I]."""

    def __init__(self, live: PrismRead, own: PrismRead) -> None:
        self.live = live
        self.own = own

    def get_markets(self) -> Sequence[PrismMarket]:
        return self.live.get_markets()

    def get_book(self, market: MarketId) -> Book:
        live = self.live.get_book(market)  # a failed live read raises: never an empty book
        mine = self.own.get_book(market)
        return Book(market=market, orders=(*live.orders, *mine.orders), read_at=live.read_at)

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return self.own.get_portfolio(evm_address)  # never the live account


class PrismReadHttp:
    """The real reads. `http` has base_url = PRISM_BASE_URL (or a MockTransport over FakePrism)."""

    def __init__(
        self,
        http: httpx.Client,
        owner_of: Callable[[str], str] = lambda o: o,
        tick: Micros = PRISM_TICK,
        net: str = PRISM_NET,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        refusal: VenueRefusal | None = None,
    ) -> None:
        self._http = http
        self.refusal = refusal or VenueRefusal()  # shared with the order client: one flag per process
        self._owner_of = owner_of
        self.tick = tick
        self.net = net
        self.clock = clock

    def _call(self, path: str, body: bytes) -> httpx.Response:
        if self.refusal.refused:  # 403 or 429 earlier: nothing more is sent
            raise PrismReadError(f"{path}: not sent, {self.refusal.detail}")
        try:
            r = self._http.post(path, content=w.frame(body),
                                headers={"content-type": "application/grpc-web+proto", "x-grpc-web": "1"})
        except httpx.HTTPError as e:
            raise PrismReadError(f"{path}: {type(e).__name__}") from None
        self.refusal.observe(path, r.status_code)
        if r.status_code != 200:
            raise PrismReadError(f"{path}: HTTP {r.status_code}")
        return r

    def get_markets(self) -> Sequence[PrismMarket]:
        out: list[PrismMarket] = []
        offset = 0
        for _ in range(100):
            r = self._call(w.GET_MARKETS, w.encode_markets_request(MARKETS_PAGE, offset))
            try:
                out += w.decode_markets(r.content, self.tick, headers=r.headers)
                listed = sum(1 for num, _ in w.fields(w.reply_payload(r.content, r.headers)) if num == 1)
            except w.WireError as e:
                raise PrismReadError(f"GetMarkets: {e}") from None
            if listed < MARKETS_PAGE:  # paused markets count too: they are on the page
                return out
            offset += MARKETS_PAGE
        return out

    def get_book(self, market: MarketId) -> Book:
        """A failed read raises PrismReadError (H1: a trailers-only gRPC error is never an empty book)."""
        r = self._call(w.GET_BOOK, w.encode_book_request(market, BOOK_DEPTH))
        try:
            return w.decode_book(market, r.content, self.clock(), owner_of=self._owner_of, headers=r.headers)
        except w.WireError as e:
            raise PrismReadError(f"GetBook {market}: {e}") from None

    def get_portfolio(self, evm_address: str) -> Portfolio:
        """A failed read of any kind is `read_ok=False` (the ledger then counts no missed reads, R18); it never
        raises and is never an empty read_ok portfolio."""
        try:
            r = self._call(w.GET_PORTFOLIO, w.encode_portfolio_request(evm_address, self.net))
            p = w.decode_portfolio(r.content, headers=r.headers)
            intents = tuple(
                o.__class__(o.intent, self._owner_of(o.owner), o.side, o.price, o.size, o.filled, o.remaining,
                            o.placed_at)
                for o in p.open_intents
            )
        except Exception:  # noqa: BLE001 - any failure is a failed read, never an exception or an empty read
            return Portfolio(open_intents=(), positions={}, read_ok=False)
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

    @property
    def refusal(self) -> VenueRefusal | None:
        """The inner client's 403/429 flag, when it has one."""
        return getattr(self.inner, "refusal", None)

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
