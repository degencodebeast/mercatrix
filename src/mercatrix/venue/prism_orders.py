"""The ONLY module that can place or cancel. Imported only by executor, ops, kit and the venue package (R7).
Lane 1, ticket 3.

`PrismOrdersClient` is the real client shape: login (challenge, signature through the AllowlistSigner, JWT in
memory only, R115, R123), place, cancel, over gRPC-web POSTs. The request encodings live behind `OrderWire`:
- `prism_order_wire.PrismOrderWire` (LIVE, ticket 03w): the real encodings and signatures through the signer.
- `venue.fake.FakeOrderWire` (PAPER and tests): the same layout with no signature, to FakePrism only.
- `PendingOrderWire` refuses everything; it stays as a safe default for a caller that has no signer.
Cancel is two steps (fact sheet 4): the on-chain `Chain.cancel_authorization`, then the off-chain
CancelPredictionIntent. The off-chain step goes out only after the on-chain step succeeded.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Protocol
from urllib.parse import unquote

import httpx

from mercatrix.domain import (
    IntentId,
    MarketId,
    Micros,
    Shares,
    Side,
    SubmitResult,
    TakeOrder,
    TxId,
    TxResult,
    yes_price_of,
)
from mercatrix.venue import prism_wire as w
from mercatrix.venue.endpoints import PRISM_NET
from mercatrix.venue.prism_wire import CancelFields, OrderWire, PlaceFields, WireFactsMissing
from mercatrix.venue.refusal import VenueRefusal

if TYPE_CHECKING:
    from mercatrix.venue.chain import Chain
    from mercatrix.venue.signer import AllowlistSigner

__all__ = [
    "LoginFailed",
    "OrderNotSent",
    "PendingOrderWire",
    "PrismOrders",
    "PrismOrdersClient",
    "StubPrismOrders",
    "WireFactsMissing",
]


class PrismOrders(Protocol):
    def login(self) -> None: ...  # challenge sign; JWT in memory only
    def new_intent_id(self, now: datetime) -> IntentId: ...  # UUIDv7 made BEFORE send
    def place(self, intent: IntentId, market: MarketId, side: Side, price: Micros, size: Shares) -> SubmitResult: ...
    def cancel(self, intent: IntentId, market: MarketId | None = None) -> SubmitResult: ...
    def take(self, order: TakeOrder) -> SubmitResult: ...


OrderNotSent = w.OrderNotSent


STEP2_WAIT = "waiting: the on-chain cancel is not yet on the mirror; step 2 not sent"


class VenueRefused(OrderNotSent):
    """Prism refused this process earlier (HTTP 403 or 429); the request was not sent."""


class LoginFailed(OrderNotSent):
    """The Prism login did not give a JWT. Holds the step and status only, never the JWT or the signature."""


class StubPrismOrders:
    """Safe: every send is REJECTED; nothing leaves the process."""

    def login(self) -> None:
        return None

    def new_intent_id(self, now: datetime) -> IntentId:
        return IntentId("00000000-0000-7000-8000-000000000000")

    def place(self, intent: IntentId, market: MarketId, side: Side, price: Micros, size: Shares) -> SubmitResult:
        return SubmitResult(intent=intent, tx=None, status="REJECTED")

    def cancel(self, intent: IntentId, market: MarketId | None = None) -> SubmitResult:
        return SubmitResult(intent=intent, tx=None, status="REJECTED")

    def take(self, order: TakeOrder) -> SubmitResult:
        return SubmitResult(intent=None, tx=None, status="REJECTED")


MISSING_FACTS = (
    "CreatePredictionIntent field numbers and types (fields 1-21) and the order signature (struct hash, prefix, "
    "low-S rule, signing scheme 3); CancelPredictionIntent sig, public_key and key_type encoding; "
    "VerifyChallenge payload and challenge signature format"
)


class PendingOrderWire:
    """Refuses everything before a request is built, signed or sent (no signer, no wire facts)."""

    requires_login = False  # it refuses every place anyway

    def _refuse(self, what: str) -> WireFactsMissing:
        return WireFactsMissing(f"Prism {what} is not built (ticket 03w, fact sheet W0j); missing: {MISSING_FACTS}")

    def challenge_request(self, account_id: str, net: str) -> bytes:
        raise self._refuse("login")

    def verify_request(self, challenge: str, signature: bytes, account_id: str, net: str) -> bytes:
        raise self._refuse("login")

    def place_request(self, f: PlaceFields) -> bytes:
        raise self._refuse("place")

    def cancel_request(self, f: CancelFields) -> bytes:
        raise self._refuse("cancel")


# grpc-status codes that mean "the server may have acted": the result is unknown, never a reject.
_UNKNOWN_GRPC = frozenset({"2", "4", "13", "14"})  # UNKNOWN, DEADLINE_EXCEEDED, INTERNAL, UNAVAILABLE


_REASON_MAX = 200


_BEARER = re.compile(r"(?i)\bbearer\s+\S+")
_JWT = re.compile(r"[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
_LONG_RUN = re.compile(r"[A-Za-z0-9+/_=-]{32,}")  # hex, base64 and base64url runs: a key, signature or token


def _clean(text: str) -> str:
    """Printable ASCII only, one line, token-shaped runs replaced by [redacted], cut short: safe to log and print.
    The scrub runs before the cut, so a token is never half shown."""
    out = " ".join("".join(ch if 32 <= ord(ch) < 127 else " " for ch in unquote(text)).split())
    for rx in (_BEARER, _JWT, _LONG_RUN):
        out = rx.sub("[redacted]", out)
    return out[:_REASON_MAX]


def classify_with_reason(r: httpx.Response) -> tuple[str, w.StdResponse | None, str | None]:
    """HTTP + gRPC-web reply -> ACCEPTED / REJECTED / UNKNOWN, the StdResponse when there is one, and a reason
    (None for ACCEPTED). The reason holds status codes and the server's own message text; never a header
    value other than grpc-status and grpc-message, never a body byte that is not decoded text.
    4xx is a known refusal; 5xx and the gRPC transient codes are unknown (the order may exist)."""
    http = f"http={r.status_code}"
    if r.status_code >= 500:
        return "UNKNOWN", None, http
    if r.status_code != 200:
        return "REJECTED", None, http
    try:
        data, trailers = w.unframe(r.content)
    except w.WireError:
        return "UNKNOWN", None, f"{http} body=undecodable"
    statuses = [st for st in (r.headers.get("grpc-status"), trailers.get("grpc-status")) if st is not None]
    if not statuses:
        return "UNKNOWN", None, f"{http} grpc-status=missing"  # never read as OK
    status = next((st for st in statuses if st != "0"), "0")
    if status != "0":
        msg = _clean(trailers.get("grpc-message") or r.headers.get("grpc-message") or "")
        reason = f"{http} grpc-status={status if status.isdigit() and len(status) <= 3 else 'invalid'}" + (f" grpc-message={msg}" if msg else "")
        return ("UNKNOWN" if status in _UNKNOWN_GRPC else "REJECTED"), None, reason
    try:
        std = w.decode_std(data[0] if data else b"")
    except w.WireError:
        return "UNKNOWN", None, f"{http} grpc-status=0 body=undecodable"
    if std.error_code == 0:
        return "ACCEPTED", std, None
    return "REJECTED", std, f"{http} grpc-status=0 error_code={std.error_code} message={_clean(std.message)}"


def classify(r: httpx.Response) -> tuple[str, w.StdResponse | None]:
    """The status and the StdResponse only (see classify_with_reason)."""
    status, std, _ = classify_with_reason(r)
    return status, std


class PrismOrdersClient:
    """The real order client. All I/O through `http` (base URL = PRISM_BASE_URL; MockTransport in tests)."""

    def __init__(
        self,
        http: httpx.Client,
        wire: OrderWire,
        signer: AllowlistSigner | None,
        account_id: str,
        evm_address: str,
        net: str = PRISM_NET,
        chain: Chain | None = None,
        refusal: VenueRefusal | None = None,
    ) -> None:
        self._http = http
        self.refusal = refusal or VenueRefusal()  # shared with the read client: one flag per process
        self.wire = wire
        self._signer = signer
        self.account_id = account_id
        self.evm_address = evm_address
        self.net = net
        self._jwt: str | None = None  # memory only (R115); never logged, never in repr
        self._markets: dict[IntentId, MarketId] = {}
        self._chain = chain  # LIVE: the on-chain first step of a cancel; None (PAPER, tests): off-chain only
        self._chain_cancelled: set[IntentId] = set()  # step 1 done: a retry goes straight to step 2
        self._chain_attempted: set[IntentId] = set()  # step 1 was sent at least once (any result): no retry after a 403
        self._step1_tx: dict[IntentId, TxId] = {}  # the step-1 receipt tx of each intent (the mirror lookup key)
        self._mirror_seen: set[IntentId] = set()  # the mirror showed our AuthorizationCanceled: step 2 may go
        self._awaiting: dict[IntentId, MarketId] = {}  # step 1 done, mirror not yet showing it: step 2 waits
        self.last_chain_result: TxResult | None = None  # the newest step-1 receipt (ops canary prints its tx id)

    def __repr__(self) -> str:
        return f"PrismOrdersClient(account={self.account_id}, logged_in={self._jwt is not None})"

    @property
    def logged_in(self) -> bool:
        return self._jwt is not None

    def _post(self, path: str, body: bytes, auth: bool) -> httpx.Response:
        if self.refusal.refused:  # 403 or 429 earlier: nothing more is sent
            raise VenueRefused(f"{path}: not sent, {self.refusal.detail}")
        headers = {"content-type": "application/grpc-web+proto", "x-grpc-web": "1"}
        if auth and self._jwt is not None:
            headers["authorization"] = self._jwt
        r = self._http.post(path, content=w.frame(body), headers=headers)
        self.refusal.observe(path, r.status_code)
        return r

    def login(self) -> None:
        """Challenge -> signature through the signer -> JWT in memory. Raises LoginFailed (or
        WireFactsMissing from the pending wire) before any order can go out."""
        from mercatrix.venue.signer import SignRefused, SignRequest

        req = self.wire.challenge_request(self.account_id, self.net)
        if self._signer is None:
            raise LoginFailed("login needs the signer")
        r = self._post(w.GET_CHALLENGE, req, auth=False)
        result, std = classify(r)
        if result != "ACCEPTED" or std is None or not std.message:
            raise LoginFailed(f"GetChallenge: HTTP {r.status_code}, result {result}")
        try:
            sig = self._signer.sign(SignRequest("prism_login_challenge", "prism", std.message.encode("ascii"), None))
        except SignRefused as e:
            raise LoginFailed(f"login signature refused: {e}") from None
        r = self._post(w.VERIFY_CHALLENGE, self.wire.verify_request(std.message, sig, self.account_id, self.net),
                       auth=False)
        result, _ = classify(r)
        token = r.headers.get("authorization")
        if result != "ACCEPTED" or not token:
            raise LoginFailed(f"VerifyChallenge: HTTP {r.status_code}, result {result}")
        self._jwt = token

    def new_intent_id(self, now: datetime) -> IntentId:
        return w.new_uuid7(now)

    def place(self, intent: IntentId, market: MarketId, side: Side, price: Micros, size: Shares) -> SubmitResult:
        """`price` is the price paid for the side bought; the wire carries limit_yes_price on both sides (R129).
        Raises OrderNotSent (WireFactsMissing) when nothing was sent; transport errors after the request may
        have left are UNKNOWN."""
        if size <= 0:
            raise OrderNotSent("order size must be positive micro-shares")
        fields = PlaceFields(
            tx_id=intent, market_id=market, side=w.side_to_wire(side), action=w.WIRE_ACTION_BUY,
            limit_yes_price=yes_price_of(side, price), qty_shares=size, account_id=self.account_id,
            evm_address=self.evm_address.lower().removeprefix("0x"), net=self.net,
        )
        if self.wire.requires_login and self._jwt is None:  # R123: never build, sign or send an order before login
            raise OrderNotSent("place: no login yet; nothing built, signed or sent")
        body = self.wire.place_request(fields)
        self._markets[intent] = market
        return self._send(w.CREATE_INTENT, body, intent, auth=True)

    def cancel(self, intent: IntentId, market: MarketId | None = None) -> SubmitResult:
        m = market or self._markets.get(intent)
        if m is None:
            raise OrderNotSent(f"cancel {intent}: market unknown")
        if self.refusal.refused:  # step 2 cannot go; the halt path sends step 1 once (chain_cancel_after_refusal)
            raise VenueRefused(f"cancel {intent}: not sent, {self.refusal.detail}")
        if self._chain is not None and intent not in self._chain_cancelled:
            self._chain_attempted.add(intent)  # before the call: the halt path never repeats an attempted step 1
            on_chain = self._chain.cancel_authorization(intent)  # step 1; never retried here
            self.last_chain_result = on_chain
            if on_chain.status != "SUCCESS":  # FAILED: not cancelled; UNKNOWN: it may be. Step 2 does not go out.
                return SubmitResult(intent=intent, tx=on_chain.tx or None,
                                    status="UNKNOWN" if on_chain.status == "UNKNOWN" else "REJECTED",
                                    reason=f"chain step 1 {on_chain.status}")
            self._chain_cancelled.add(intent)
            self._step1_tx[intent] = on_chain.tx
        if not self._mirror_shows_cancel(intent):  # step 2 only after the on-chain stop is visible (ticket 30)
            self._awaiting[intent] = m
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=STEP2_WAIT)
        self._awaiting.pop(intent, None)
        return self._step2(intent, m)

    def _step2(self, intent: IntentId, m: MarketId) -> SubmitResult:
        body = self.wire.cancel_request(CancelFields(market_id=m, tx_id=intent, net=self.net,
                                                     account_id=self.account_id))
        return self._send(w.CANCEL_INTENT, body, intent, auth=False)

    def _mirror_shows_cancel(self, intent: IntentId) -> bool:
        """One bounded read-only mirror GET (never a sleep). A chain without the check (PAPER, test doubles) needs
        no wait. A failed read is "not seen yet", never a send."""
        if self._chain is None or intent in self._mirror_seen:
            return True
        check = getattr(self._chain, "authorization_canceled", None)
        if check is None:
            return True
        try:
            seen = bool(check(intent, self._step1_tx.get(intent, TxId(""))))
        except Exception:  # noqa: BLE001 - a mirror error is not seen yet
            return False
        if seen:
            self._mirror_seen.add(intent)
        return seen

    def awaiting_step2(self) -> list[IntentId]:
        """Orders whose step 1 is done and whose step 2 waits for the mirror (sorted)."""
        return sorted(self._awaiting)

    def drop_wait(self, intent: IntentId) -> None:
        self._awaiting.pop(intent, None)

    def finish_cancel(self, intent: IntentId) -> SubmitResult | None:
        """One non-blocking check for a waiting order: step 2 goes if the mirror shows the on-chain cancel, else
        None (nothing sent). Never sends step 1, never sleeps; after a refusal it sends nothing."""
        m = self._awaiting.get(intent)
        if m is None or self.refusal.refused or not self._mirror_shows_cancel(intent):
            return None
        del self._awaiting[intent]
        return self._step2(intent, m)

    def chain_cancel_after_refusal(self, intent: IntentId) -> TxResult | None:
        """After a 403 or 429 only: the on-chain step 1 (Hedera, not Prism) for one open order, at most ONCE per
        intent for the life of this process, counting an attempt made by a normal cancel, whatever the result (no retry of an UNKNOWN). No Prism request.
        None when there is no chain, step 1 is done already, or it was tried after the refusal."""
        if self._chain is None or intent in self._chain_cancelled or intent in self._chain_attempted:
            return None
        self._chain_attempted.add(intent)  # before the call: an exception is not retried either
        result = self._chain.cancel_authorization(intent)
        self.last_chain_result = result
        if result.status == "SUCCESS":
            self._chain_cancelled.add(intent)
        return result

    def _send(self, path: str, body: bytes, intent: IntentId, auth: bool) -> SubmitResult:
        try:
            r = self._post(path, body, auth)
        except httpx.ConnectError as e:
            return SubmitResult(intent=intent, tx=None, status="REJECTED", reason=type(e).__name__)  # never left
        except httpx.HTTPError as e:
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=type(e).__name__)
        result, _, reason = classify_with_reason(r)
        return SubmitResult(intent=intent, tx=None, status=result, reason=reason)  # type: ignore[arg-type]

    def take(self, order: TakeOrder) -> SubmitResult:
        return SubmitResult(intent=None, tx=None, status="REJECTED")  # below the cut line
