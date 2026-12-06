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
STEP2_NOTYET = "waiting: Prism said the authorization is still active on-chain; step 2 is re-sent next tick"
STEP2_REFUSED = "stopped: cancel step 2 was refused; not re-sent"
STEP1_LIMIT = "stopped: cancel step 1 was sent twice; not sent again"
MIRROR_MIN_GAP_S = 5.0  # the tick poll reads the mirror for one intent at most this often
STEP2_NOTYET_MAX = 6  # step-2 sends per intent while Prism answers NOT-YET, then a HALT
STEP2_SEND_MAX = 12  # a hard ceiling of step-2 sends per intent, whatever the replies were
STEP1_MAX = 2  # step-1 sends per intent (one re-send after an UNKNOWN, mirror checked first)


def is_not_yet(reason: str | None) -> bool:
    """The NOT-YET reply of Prism's step 2: HTTP 200, grpc-status 2 and the phrase "authorization is still active
    on-chain" (the phrase only: Prism may reword the rest). A state, not a refusal [E: B6b]."""
    return bool(reason and reason.startswith("http=200 ") and re.search(r"grpc-status=2(?!\d)", reason)
                and "authorization is still active on-chain" in reason.lower())


def is_pending_reason(reason: str | None) -> bool:
    """A cancel result that means "in progress": the mirror wait or a NOT-YET reply, not an unknown outcome."""
    return reason in (STEP2_WAIT, STEP2_NOTYET) or is_not_yet(reason)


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


def scrub_reason(text: str) -> str:
    """A refusal text of ours for a reason field: printable, one line, token-shaped runs redacted, cut short."""
    return _clean(text)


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
        self.mirror_errors = 0  # mirror reads that raised (timeout, connection): the tick poll stops on the first
        self._mirror_read_at: dict[IntentId, datetime] = {}  # newest mirror read per intent (the tick poll's throttle)
        self._mirror_seen: set[IntentId] = set()  # the mirror showed our AuthorizationCanceled: step 2 may go
        self._awaiting: dict[IntentId, MarketId] = {}  # step 1 done, mirror not yet showing it: step 2 waits
        self._notyet: dict[IntentId, MarketId] = {}  # step 2 got the NOT-YET reply: the tick poll re-sends it
        self._step2_sends: dict[IntentId, int] = {}
        self._step1_count: dict[IntentId, int] = {}  # step-1 sends per intent (never more than STEP1_MAX)
        self._step1_txs: dict[IntentId, list[TxId]] = {}
        self._step1_unknown: set[IntentId] = set()  # the latest step 1 came back UNKNOWN
        self._stopped: dict[IntentId, str] = {}  # no further cancel send of any kind for these (a HALT was asked)
        self._halts: list[tuple[IntentId, str]] = []  # drained by the executor into HALT reconcile_mismatch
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
        if intent in self._stopped:  # a HALT was asked for this intent: nothing more is sent
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=self._stopped[intent])
        if intent in self._notyet:  # the NOT-YET re-send belongs to the tick poll: at most one per tick
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=STEP2_NOTYET)
        if self._chain is not None and intent not in self._chain_cancelled:
            early = self._step1(intent, m)
            if early is not None:
                return early
        if not self._mirror_shows_cancel(intent):  # step 2 only after the on-chain stop is visible (ticket 30)
            self._awaiting[intent] = m
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=STEP2_WAIT)
        return self._step2(intent, m)

    def _stop(self, intent: IntentId, reason: str, detail: str) -> SubmitResult:
        """No further cancel send for this intent; the executor turns the detail into HALT reconcile_mismatch
        (once per intent)."""
        if intent in self._stopped:
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=self._stopped[intent])
        self._stopped[intent] = reason
        self._awaiting.pop(intent, None)
        self._notyet.pop(intent, None)
        self._halts.append((intent, detail))
        return SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=reason)

    def take_halts(self) -> list[tuple[IntentId, str]]:
        out, self._halts = self._halts, []
        return out

    def _step1(self, intent: IntentId, m: MarketId) -> SubmitResult | None:
        """The on-chain step 1, at most STEP1_MAX sends per intent. After an UNKNOWN the mirror is read first:
        the cancel shows -> no re-send; absent -> ONE re-send; then a HALT. None: go on to step 2."""
        n = self._step1_count.get(intent, 0)
        if n >= 1 and intent in self._step1_unknown and self._mirror_shows_cancel(intent, strict=True):
            self._chain_cancelled.add(intent)  # the unknown first send did reach consensus
            return None
        if n >= STEP1_MAX:
            return self._stop(intent, STEP1_LIMIT, f"cancel step 1 sent {n} times for {intent}: the on-chain cancel "
                                                   "is not on the mirror; no third send")
        assert self._chain is not None
        self._step1_count[intent] = n + 1
        self._chain_attempted.add(intent)  # before the call: the halt path never repeats an attempted step 1
        on_chain = self._chain.cancel_authorization(intent)
        self.last_chain_result = on_chain
        if on_chain.tx:
            self._step1_txs.setdefault(intent, []).append(on_chain.tx)
        if on_chain.status != "SUCCESS":  # FAILED: not cancelled; UNKNOWN: it may be. Step 2 does not go out.
            if on_chain.status == "UNKNOWN":
                self._step1_unknown.add(intent)
            return SubmitResult(intent=intent, tx=on_chain.tx or None,
                                status="UNKNOWN" if on_chain.status == "UNKNOWN" else "REJECTED",
                                reason=f"chain step 1 {on_chain.status}")
        self._step1_unknown.discard(intent)
        self._chain_cancelled.add(intent)
        return None

    def _step2(self, intent: IntentId, m: MarketId) -> SubmitResult:
        """One step-2 send, then the ticket 30 rules on its reply. NOT-YET (grpc-status 2, "still active
        on-chain"): re-sent by the tick poll, at most one per tick and STEP2_NOTYET_MAX in all, then a HALT. Any
        other refusal (an HTTP 4xx or a gRPC reject; not a std error such as "unknown order"): never re-sent, a HALT. 403 and 429 are the venue_refused
        flag's business (no second HALT here)."""
        if self._step2_sends.get(intent, 0) >= STEP2_SEND_MAX:
            return self._stop(intent, STEP2_REFUSED, f"cancel step 2 of {intent}: {STEP2_SEND_MAX} sends and the "
                                                     "order has not left; not sent again")
        self._awaiting.pop(intent, None)
        self._notyet.pop(intent, None)
        n = self._step2_sends[intent] = self._step2_sends.get(intent, 0) + 1
        body = self.wire.cancel_request(CancelFields(market_id=m, tx_id=intent, net=self.net,
                                                     account_id=self.account_id))
        r = self._send(w.CANCEL_INTENT, body, intent, auth=False)
        if (r.status == "REJECTED" and r.reason is not None and r.reason.startswith("http=")
                and "error_code=" not in r.reason and not self.refusal.refused):  # an HTTP 4xx or a gRPC reject
            self._stop(intent, STEP2_REFUSED, f"cancel step 2 of {intent} was refused ({r.reason}); not re-sent")
        elif is_not_yet(r.reason):
            if n >= STEP2_NOTYET_MAX:
                self._stop(intent, STEP2_REFUSED, f"cancel step 2 of {intent}: still not confirmed on-chain after "
                                                  f"{n} sends; not re-sent")
            else:
                self._notyet[intent] = m
        return r

    def _mirror_shows_cancel(self, intent: IntentId, strict: bool = False) -> bool:
        """One bounded read-only mirror GET per step-1 tx (never a sleep). A chain without the check (PAPER, test
        doubles) needs no wait, unless `strict`. A failed read is "not seen yet", never a send."""
        if self._chain is None or intent in self._mirror_seen:
            return True
        check = getattr(self._chain, "authorization_canceled", None)
        if check is None:
            return not strict
        txs = self._step1_txs.get(intent) or [TxId("")]
        for tx in txs:
            try:
                if check(intent, tx):
                    self._mirror_seen.add(intent)
                    return True
            except Exception:  # noqa: BLE001 - a mirror error is not seen yet
                self.mirror_errors += 1
                break  # one slow read is enough: the other step-1 txs wait for the next check
        return False

    def awaiting_step2(self) -> list[IntentId]:
        """Orders whose step 2 the tick poll may send: waiting for the mirror, or NOT-YET re-sends (sorted)."""
        return sorted({*self._awaiting, *self._notyet})

    def drop_wait(self, intent: IntentId) -> None:
        self._awaiting.pop(intent, None)
        self._notyet.pop(intent, None)

    def finish_cancel(self, intent: IntentId, now: datetime | None = None) -> SubmitResult | None:
        """One non-blocking step for a waiting order: step 2 goes if the mirror shows the on-chain cancel (or it is
        a NOT-YET re-send), else None (nothing sent). Never sends step 1, never sleeps; after a refusal or a stop
        it sends nothing."""
        m = self._awaiting.get(intent) or self._notyet.get(intent)
        if m is None or self.refusal.refused or intent in self._stopped:
            return None
        if intent in self._awaiting:
            last = self._mirror_read_at.get(intent)
            if now is not None and last is not None and (now - last).total_seconds() < MIRROR_MIN_GAP_S:
                return None  # cheap when the mirror is slow: one read per intent per MIRROR_MIN_GAP_S
            if now is not None:
                self._mirror_read_at[intent] = now
            if not self._mirror_shows_cancel(intent):
                return None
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
