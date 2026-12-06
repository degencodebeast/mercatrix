"""FakePrism (an httpx MockTransport handler) and FakeChain test doubles (R25). Lane 1, ticket 3.

FakePrism behaves like the venue where we know the venue [E research 01, 07]: `place` keeps the client-made
`tx_id` and GetBook shows that same id; a cancel of an unknown id is refused; a cancel of a non-live order
answers its current state; slow cancels, never-removed orders, dropped reads and HTTP faults can be injected.
Reads use the real codec (prism_wire). Place, cancel and login read the real field layout (prism_order_wire);
FakePrism never verifies signatures. It does not import prism_orders (R7).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import httpx

from mercatrix.domain import (
    BookOrder,
    IntentId,
    MarketId,
    Micros,
    PrismMarket,
    Shares,
    Side,
    TxId,
    TxResult,
    Usd,
    usd_micros,
    yes_price_of,
)
from mercatrix.venue import prism_order_wire as ow
from mercatrix.venue import prism_wire as w
from mercatrix.venue.chain import approve_body, cancel_authorization_params, contract_call_body, topic_submit_body

if TYPE_CHECKING:
    from mercatrix.venue.prism_read import PrismRead
    from mercatrix.venue.signer import AllowlistSigner

FakeState = Literal["OPEN", "CANCELED", "FILLED"]


class FakeOrderWire:
    """PAPER and test-seam wire: the real field layout (prism_order_wire) with no signature and no key, so FakePrism
    reads the same bytes the real wire writes. Never used in LIVE."""

    requires_login = False  # FakePrism needs no login unless a test sets require_login

    def challenge_request(self, account_id: str, net: str) -> bytes:
        return ow.encode_challenge_request(account_id, net)

    def verify_request(self, challenge: str, signature: bytes, account_id: str, net: str) -> bytes:
        return ow.encode_verify_request("", challenge, account_id, net)

    def place_request(self, f: w.PlaceFields) -> bytes:
        return ow.encode_place_request(ow.PlaceRequest(
            tx_id=f.tx_id, net=f.net, market_id=f.market_id, account_id=f.account_id, signature="", public_key="",
            evm_address=f.evm_address, version=ow.SIGNING_SCHEME, chain_id=ow.CHAIN_ID, verifying_contract="",
            side=f.side, action=f.action, limit_yes_price=f.limit_yes_price, qty_shares=f.qty_shares,
            collateral_cap=ow.collateral_cap(f.side, f.limit_yes_price, f.qty_shares), deadline=0,
        ))

    def cancel_request(self, f: w.CancelFields) -> bytes:
        return ow.encode_cancel_request(ow.CancelRequest(
            market_id=f.market_id, tx_id=f.tx_id, net=f.net, account_id=f.account_id, signature="", public_key="",
            scheme=ow.SIGNING_SCHEME,
        ))

    @staticmethod
    def decode_place(b: bytes) -> w.PlaceFields:
        return ow.place_fields_of(ow.decode_place_request(b))

    @staticmethod
    def decode_cancel(b: bytes) -> w.CancelFields:
        r = ow.decode_cancel_request(b)
        return w.CancelFields(market_id=r.market_id, tx_id=r.tx_id, net=r.net, account_id=r.account_id)


def _s(v: int | bytes | None) -> str:
    return v.decode() if isinstance(v, bytes) else ""


def _i(v: int | bytes | None) -> int:
    return v if isinstance(v, int) else 0


@dataclass
class _Own:
    order: BookOrder
    market: MarketId
    state: FakeState = "OPEN"
    hide_after_reads: int | None = None  # set by a cancel: book reads left before the order leaves the book


@dataclass
class FakePrism:
    """httpx.MockTransport handler. Use `httpx.MockTransport(fake)`."""

    upstream: PrismRead | None = None  # foreign markets and books (PAPER: the walking path)
    account_id: str = "0.0.1001"
    require_login: bool = False  # True: an order call without the JWT gets HTTP 401
    cancel_delay_reads: int = 0  # slow cancels: book reads that still show a cancelled order
    requests: list[str] = field(default_factory=list)  # every path, in order
    places: list[w.PlaceFields] = field(default_factory=list)
    place_requests: list[ow.PlaceRequest] = field(default_factory=list)  # every field the wire sent
    cancel_requests: list[ow.CancelRequest] = field(default_factory=list)
    verify_requests: list[ow.VerifyRequest] = field(default_factory=list)
    cancels: list[str] = field(default_factory=list)
    crossed: list[str] = field(default_factory=list)  # places that would match a resting order (must stay [])
    never_remove: set[str] = field(default_factory=set)  # orders a cancel never removes
    cancel_error: tuple[int, str] | None = None  # CancelPredictionIntent answers this grpc-status and message
    fail_next: dict[str, list[int]] = field(default_factory=dict)  # path -> HTTP statuses for the next calls (0: ok)
    markets: list[PrismMarket] = field(default_factory=list)
    foreign: dict[MarketId, list[BookOrder]] = field(default_factory=dict)
    positions: dict[str, tuple[int, int]] = field(default_factory=dict)
    jwt: str | None = None
    challenge: str = "4815162342"
    _own: dict[str, _Own] = field(default_factory=dict)
    _wire: FakeOrderWire = field(default_factory=FakeOrderWire)

    # --- test controls ------------------------------------------------------------------------

    def seed(self, market: MarketId, orders: list[BookOrder]) -> None:
        self.foreign.setdefault(market, []).extend(orders)

    def state(self, intent: str) -> FakeState | None:
        """R25: an unknown id -> None; else the current state."""
        o = self._own.get(intent)
        return None if o is None else o.state

    def resting(self, market: MarketId | None = None) -> list[BookOrder]:
        """Own orders GetBook still shows (open, or cancelled but still in a slow-cancel window)."""
        return [
            o.order for o in self._own.values()
            if (market is None or o.market == market)
            and (o.state == "OPEN" or (o.state == "CANCELED" and (o.hide_after_reads or 0) > 0))
        ]

    # --- the handler --------------------------------------------------------------------------

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.requests.append(path)
        queued = self.fail_next.get(path)
        if queued:
            status = queued.pop(0)
            if status:  # 0 = answer this call normally, then go on with the queue
                return httpx.Response(status)
        data, _ = w.unframe(req.content)
        body = data[0] if data else b""
        handlers: dict[str, Callable[[httpx.Request, bytes], httpx.Response]] = {
            w.GET_BOOK: self._book,
            w.GET_MARKETS: self._markets,
            w.GET_PORTFOLIO: self._portfolio,
            w.GET_CHALLENGE: self._challenge,
            w.VERIFY_CHALLENGE: self._verify,
            w.CREATE_INTENT: self._place,
            w.CANCEL_INTENT: self._cancel,
        }
        h = handlers.get(path)
        if h is None:
            return _reply(b"", status=12, message="unimplemented")
        return h(req, body)

    def _all_markets(self) -> list[PrismMarket]:
        out = list(self.upstream.get_markets()) if self.upstream else []
        return out + [m for m in self.markets if m.market not in {x.market for x in out}]

    def _markets(self, req: httpx.Request, body: bytes) -> httpx.Response:
        v = dict(w.fields(body))
        limit, offset = _i(v.get(1)) or 100, _i(v.get(2))
        return _reply(w.encode_markets(self._all_markets()[offset : offset + limit]))

    def _book(self, req: httpx.Request, body: bytes) -> httpx.Response:
        market, _depth = w.decode_book_request(body)
        orders = list(self.upstream.get_book(market).orders) if self.upstream else []
        orders += self.foreign.get(market, [])
        for o in self._own.values():
            if o.market != market:
                continue
            if o.state == "OPEN":
                orders.append(o.order)
            elif o.state == "CANCELED" and o.hide_after_reads:
                orders.append(o.order)
                o.hide_after_reads -= 1
        return _reply(w.encode_book_snapshot([w.wire_order_of(o) for o in orders]))

    def _portfolio(self, req: httpx.Request, body: bytes) -> httpx.Response:
        intents = [
            w.WireIntent(o.order.intent, o.market, self.account_id, w.side_to_wire(o.order.side), 0,
                         yes_price_of(o.order.side, o.order.price), o.order.size, o.order.filled)
            for o in self._own.values() if o.state == "OPEN"
        ]
        return _reply(w.encode_portfolio(self.positions, intents))

    def _challenge(self, req: httpx.Request, body: bytes) -> httpx.Response:
        return _reply(w.encode_std(self.challenge))

    def _verify(self, req: httpx.Request, body: bytes) -> httpx.Response:
        self.verify_requests.append(ow.decode_verify_request(body))
        self.jwt = f"fake-jwt-{len(self.requests)}"
        return _reply(w.encode_std("ok"), headers={"authorization": self.jwt})

    def _authorized(self, req: httpx.Request) -> bool:
        return not self.require_login or (self.jwt is not None and req.headers.get("authorization") == self.jwt)

    def _place(self, req: httpx.Request, body: bytes) -> httpx.Response:
        if not self._authorized(req):
            return httpx.Response(401)
        f = FakeOrderWire.decode_place(body)
        self.places.append(f)
        self.place_requests.append(ow.decode_place_request(body))
        if f.tx_id in self._own:
            return _reply(w.encode_std("duplicate tx_id", 6))
        side: Side = "BUY_YES" if f.side == w.WIRE_SIDE_YES else "BUY_NO"
        price = yes_price_of(side, Micros(f.limit_yes_price))
        market = MarketId(f.market_id)
        if self._would_match(market, side, f.limit_yes_price):
            self.crossed.append(f.tx_id)
        order = BookOrder(IntentId(f.tx_id), self.account_id, side, price, Shares(f.qty_shares), Shares(0),
                          Shares(f.qty_shares), None)
        self._own[f.tx_id] = _Own(order, market)
        return _reply(w.encode_std("accepted"))

    def _would_match(self, market: MarketId, side: Side, yes: int) -> bool:
        book = (list(self.upstream.get_book(market).orders) if self.upstream else []) + self.foreign.get(market, [])
        book += [o.order for o in self._own.values() if o.market == market and o.state == "OPEN"]
        for o in book:
            oy = yes_price_of(o.side, o.price)
            if side == "BUY_YES" and o.side == "BUY_NO" and oy <= yes:
                return True
            if side == "BUY_NO" and o.side == "BUY_YES" and oy >= yes:
                return True
        return False

    def _cancel(self, req: httpx.Request, body: bytes) -> httpx.Response:
        f = FakeOrderWire.decode_cancel(body)
        self.cancel_requests.append(ow.decode_cancel_request(body))
        self.cancels.append(f.tx_id)
        if self.cancel_error is not None:
            return _reply(b"", self.cancel_error[0], self.cancel_error[1])
        o = self._own.get(f.tx_id)
        if o is None:
            return _reply(w.encode_std("unknown tx_id", 5))
        if o.state != "OPEN":
            return _reply(w.encode_std(o.state))  # a non-live order: its current state
        if f.tx_id in self.never_remove:
            return _reply(w.encode_std("accepted"))
        o.state = "CANCELED"
        o.hide_after_reads = self.cancel_delay_reads
        return _reply(w.encode_std("accepted"))

    def fill(self, intent: str, shares: int) -> None:
        """Test control: fill part of an own order (position grows on the side bought)."""
        o = self._own[intent]
        filled = o.order.filled + shares
        o.order = BookOrder(o.order.intent, o.order.owner, o.order.side, o.order.price, o.order.size,
                            Shares(filled), Shares(o.order.size - filled), None)
        yes, no = self.positions.get(o.market, (0, 0))
        self.positions[o.market] = (yes + shares, no) if o.order.side == "BUY_YES" else (yes, no + shares)
        if filled >= o.order.size:
            o.state = "FILLED"


def _reply(payload: bytes, status: int = 0, message: str = "", headers: dict[str, str] | None = None
           ) -> httpx.Response:
    h = {"content-type": "application/grpc-web+proto"}
    h.update(headers or {})
    return httpx.Response(200, content=w.grpc_body(payload, status, message), headers=h)


# --- FakeChain ------------------------------------------------------------------------------


@dataclass
class FakeChain:
    """In-memory chain. With a signer, every write passes the real AllowlistSigner on a real body (R9)."""

    signer: AllowlistSigner | None = None
    account_id: str = "0.0.1001"
    usdc_token_id: str = "0.0.456858"
    prism_contract_id: str = "0.0.10942279"
    usdc: Usd = Usd(4.4)  # noqa: RUF009 - NewType call, a float at runtime
    allowance: Usd = Usd(0.0)  # noqa: RUF009
    hbar: float = 27.0
    key: Literal["ED25519", "ECDSA_SECP256K1"] = "ED25519"
    approves: list[Usd] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    topics: dict[str, list[bytes]] = field(default_factory=dict)
    fail_writes: bool = False
    message_fee_hbar: float = 0.0  # R46: what the fake mirror node reports per HCS message
    mirror_lag_checks: int = 0  # ticket 30: the fake mirror shows a cancel only from this many checks on
    mirror_checks: dict[str, int] = field(default_factory=dict)
    _n: int = 0

    def _tx(self) -> TxId:
        self._n += 1
        return TxId(f"{self.account_id}@1796400000.{self._n:09d}")

    def _signed(self, kind: str, target: str, body: bytes, amount: Usd | None) -> bool:
        if self.signer is None:
            return True
        from mercatrix.venue.signer import SignRefused, SignRequest

        try:
            self.signer.sign(SignRequest(kind, target, body, amount))  # type: ignore[arg-type]
        except SignRefused:
            return False
        return True

    def approve_usdc(self, amount: Usd) -> TxResult:
        body = approve_body(self.usdc_token_id, self.account_id, self.prism_contract_id, usd_micros(amount))
        if self.fail_writes or not self._signed("token_approve_usdc", self.usdc_token_id, body, amount):
            return TxResult(tx=TxId(""), status="FAILED")
        self.approves.append(amount)
        self.allowance = amount
        return TxResult(tx=self._tx(), status="SUCCESS")

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        body = contract_call_body(self.prism_contract_id, cancel_authorization_params(intent), payer=self.account_id)
        if self.fail_writes or not self._signed("contract_call_prism", self.prism_contract_id, body, None):
            return TxResult(tx=TxId(""), status="FAILED")
        self.cancelled.append(intent)
        return TxResult(tx=self._tx(), status="SUCCESS")

    def authorization_canceled(self, intent: IntentId, step1_tx: TxId) -> bool:
        n = self.mirror_checks[intent] = self.mirror_checks.get(intent, 0) + 1
        return intent in self.cancelled and n > self.mirror_lag_checks

    def settle_take(self, take_payload: bytes) -> TxResult:
        return TxResult(tx=TxId(""), status="FAILED")

    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]:
        if self.fail_writes or not self._signed("topic_message_submit", topic, topic_submit_body(topic, message, payer=self.account_id),
                                                None):
            return TxResult(tx=TxId(""), status="FAILED"), None
        msgs = self.topics.setdefault(topic, [])
        msgs.append(message)
        return TxResult(tx=self._tx(), status="SUCCESS"), len(msgs)

    def usdc_balance(self) -> Usd:
        return self.usdc

    def usdc_allowance(self) -> Usd:
        return self.allowance

    def hbar_balance(self) -> float:
        return self.hbar

    def key_type(self) -> Literal["ED25519", "ECDSA_SECP256K1"]:
        return self.key

    def topic_messages(self, topic: str, after_seq: int | None) -> list[bytes]:
        return list(self.topics.get(topic, [])[after_seq or 0 :])

    def fee_per_message_hbar(self, topic: str, last_n: int) -> float:
        return self.message_fee_hbar

