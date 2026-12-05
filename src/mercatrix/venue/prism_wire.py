"""gRPC-web framing and a hand-written protobuf codec for the Prism public reads. Pure. Lane 1, ticket 3.

Field numbers come from the message descriptors in the Prism web app (research 07) [E]. GetBook is checked
against a recorded public reply (R111, tests/fixtures/r111). The place, cancel and login request encodings and
their signatures are NOT here: they are ticket 03w (prism_orders.PendingOrderWire refuses them until then).

Facts from the recorded GetBook [E]: `limit_yes_price` is the YES price on both sides (an ask at 94c is a
BUY NO with limit_yes_price 940000); a bid leaves `side` out (proto3 default 0 = YES); `account_id` is in
0.0.x form in that reply. The book carries `shares_remaining` only, not the filled amount: a BookOrder from
GetBook has filled 0 and size = remaining; filled amounts come from GetUserPortfolio `shares_filled` (R128).
"""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from mercatrix.domain import (
    MICROS_PER_UNIT,
    Book,
    BookOrder,
    IntentId,
    MarketId,
    Micros,
    Portfolio,
    PrismKey,
    PrismMarket,
    Shares,
    Side,
    yes_price_of,
)

DATA_FLAG = 0x00
TRAILER_FLAG = 0x80

# Request paths (one place for the Prism method names).
GET_BOOK = "/clob.ClobPublic/GetBook"
GET_MARKETS = "/api.ApiServicePublic/GetMarkets"
GET_PORTFOLIO = "/api.ApiServicePublic/GetUserPortfolio"
GET_CHALLENGE = "/api.ApiAuth/GetChallenge"
VERIFY_CHALLENGE = "/api.ApiAuth/VerifyChallenge"
CREATE_INTENT = "/api.ApiServicePublic/CreatePredictionIntent"
CANCEL_INTENT = "/api.ApiServicePublic/CancelPredictionIntent"

# The wire side enum (research 07 [E], confirmed by the recorded book: asks carry side 1).
WIRE_SIDE_YES = 0
WIRE_SIDE_NO = 1
WIRE_ACTION_BUY = 0


class WireError(ValueError):
    """A reply that does not decode. Never holds request secrets."""


def _only_wire_errors[F: Callable[..., Any]](fn: F) -> F:
    """A decoder raises WireError only: a bad value (time out of range, bad text) is a bad reply, not a crash."""

    @functools.wraps(fn)
    def wrapped(*a: Any, **k: Any) -> Any:
        try:
            return fn(*a, **k)
        except WireError:
            raise
        except (ValueError, OverflowError, OSError, TypeError) as e:
            raise WireError(f"bad reply value: {type(e).__name__}") from None

    return wrapped  # type: ignore[return-value]


# --- gRPC-web framing -----------------------------------------------------------------------


def frame(message: bytes, flag: int = DATA_FLAG) -> bytes:
    """Flag byte + 4-byte big-endian length + payload."""
    return bytes([flag]) + len(message).to_bytes(4, "big") + message


def unframe(body: bytes) -> tuple[list[bytes], dict[str, str]]:
    """Data frames and trailers (`grpc-status`, `grpc-message`). A cut frame raises WireError."""
    data: list[bytes] = []
    trailers: dict[str, str] = {}
    i = 0
    while i < len(body):
        if i + 5 > len(body):
            raise WireError("cut frame header")
        flag = body[i]
        n = int.from_bytes(body[i + 1 : i + 5], "big")
        payload = body[i + 5 : i + 5 + n]
        if len(payload) != n:
            raise WireError("cut frame payload")
        if flag & TRAILER_FLAG:
            for line in payload.decode("ascii", errors="replace").split("\r\n"):
                if ":" in line:
                    k, v = line.split(":", 1)
                    trailers[k.strip().lower()] = v.strip()
        else:
            data.append(payload)
        i += 5 + n
    return data, trailers


def trailer_frame(status: int = 0, message: str = "") -> bytes:
    text = f"grpc-status:{status}\r\n" + (f"grpc-message:{message}\r\n" if message else "")
    return frame(text.encode("ascii"), TRAILER_FLAG)


# --- protobuf (varint and length-delimited only; that is all these messages use) ------------


def _varint(n: int) -> bytes:
    if n < 0:
        n &= (1 << 64) - 1  # proto int32/int64 negatives are 10-byte two's complement
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_varint(b: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(b):
            raise WireError("cut varint")
        x = b[i]
        i += 1
        result |= (x & 0x7F) << shift
        if x < 0x80:
            return result, i
        shift += 7
        if shift > 63:
            raise WireError("varint too long")


Field = tuple[int, int | bytes]


def fields(b: bytes) -> Iterator[Field]:
    """(field number, value) pairs: an int for wire type 0, bytes for wire type 2; 64- and 32-bit skipped."""
    i = 0
    while i < len(b):
        key, i = _read_varint(b, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _read_varint(b, i)
            yield num, v
        elif wt == 2:
            n, i = _read_varint(b, i)
            if i + n > len(b):
                raise WireError("cut length-delimited field")
            yield num, b[i : i + n]
            i += n
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        else:
            raise WireError(f"unsupported wire type {wt}")


def enc_int(num: int, v: int) -> bytes:
    return b"" if v == 0 else _varint(num << 3) + _varint(v)


def enc_bytes(num: int, v: bytes) -> bytes:
    return _varint((num << 3) | 2) + _varint(len(v)) + v


def enc_str(num: int, v: str) -> bytes:
    return b"" if v == "" else enc_bytes(num, v.encode("utf-8"))


def _str(v: int | bytes) -> str:
    if not isinstance(v, bytes):
        raise WireError("expected a string field")
    try:
        return v.decode("utf-8")
    except UnicodeDecodeError:
        raise WireError("invalid UTF-8 in a string field") from None


def _int(v: int | bytes) -> int:
    if not isinstance(v, int):
        raise WireError("expected a varint field")
    return v


# --- UUIDv7 (R16, R28) ----------------------------------------------------------------------

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def new_uuid7(now: datetime) -> IntentId:
    """A UUIDv7 made by our client BEFORE send (R16): 48-bit Unix ms, version 7, variant 10, random rest."""
    ms = ((now - _EPOCH) // timedelta(milliseconds=1)) & ((1 << 48) - 1)  # exact: no float rounding
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | (0x7 << 76) | ((rand >> 62) & 0xFFF) << 64 | (0b10 << 62) | (rand & ((1 << 62) - 1))
    h = f"{value:032x}"
    return IntentId(f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}")


def uuid7_time(intent: IntentId, now: datetime) -> datetime | None:
    """Creation time from a UUIDv7 id: first 48 bits = Unix ms; version nibble 7; RFC 9562 variant.
    None if not UUIDv7 or the time is after `now` (R28)."""
    h = intent.replace("-", "")
    if len(h) != 32 or len(intent) != 36 or [len(p) for p in intent.split("-")] != [8, 4, 4, 4, 12]:
        return None
    try:
        value = int(h, 16)
    except ValueError:
        return None
    if (value >> 76) & 0xF != 7 or (value >> 62) & 0b11 != 0b10:
        return None
    t = _EPOCH + timedelta(milliseconds=value >> 80)
    return None if t > now else t


# --- GetBook (R111) -------------------------------------------------------------------------


def encode_book_request(market: MarketId, depth: int) -> bytes:
    """clob.BookRequest {1 market_id, 2 depth}."""
    return enc_str(1, market) + enc_int(2, depth)


def decode_book_request(b: bytes) -> tuple[MarketId, int]:
    market, depth = "", 0
    for num, v in fields(b):
        if num == 1:
            market = _str(v)
        elif num == 2:
            depth = _int(v)
    return MarketId(market), depth


@dataclass(frozen=True)
class WireOrder:
    """clob.OrderDetail {1 tx_id, 2 account_id, 6 limit_yes_price, 7 shares_remaining, 8 side, 9 action}."""

    tx_id: str
    account_id: str
    limit_yes_price: int
    shares_remaining: int
    side: int
    action: int


def _wire_side(side: int, action: int) -> Side:
    if action != WIRE_ACTION_BUY:
        raise WireError(f"unexpected order action {action} (only BUY is known)")
    if side == WIRE_SIDE_YES:
        return "BUY_YES"
    if side == WIRE_SIDE_NO:
        return "BUY_NO"
    raise WireError(f"unknown order side {side}")


def side_to_wire(side: Side) -> int:
    return WIRE_SIDE_YES if side == "BUY_YES" else WIRE_SIDE_NO


def decode_order_detail(b: bytes) -> WireOrder:
    vals: dict[int, int | bytes] = {}
    for num, v in fields(b):
        vals[num] = v
    return WireOrder(
        tx_id=_str(vals.get(1, b"")),
        account_id=_str(vals.get(2, b"")),
        limit_yes_price=_int(vals.get(6, 0)),
        shares_remaining=_int(vals.get(7, 0)),
        side=_int(vals.get(8, 0)),
        action=_int(vals.get(9, 0)),
    )


def encode_order_detail(o: WireOrder) -> bytes:
    return (
        enc_str(1, o.tx_id) + enc_str(2, o.account_id) + enc_int(6, o.limit_yes_price)
        + enc_int(7, o.shares_remaining) + enc_int(8, o.side) + enc_int(9, o.action)
    )


def book_order_of(o: WireOrder, owner: str) -> BookOrder:
    """A wire order as a BookOrder. Price = the price paid for the side bought (domain rule)."""
    side = _wire_side(o.side, o.action)
    if not 0 < o.limit_yes_price < MICROS_PER_UNIT:
        raise WireError("limit_yes_price outside (0, 1_000_000)")
    return BookOrder(
        intent=IntentId(o.tx_id),
        owner=owner,
        side=side,
        price=yes_price_of(side, Micros(o.limit_yes_price)),  # BUY_NO: 1 - yes price
        size=Shares(o.shares_remaining),
        filled=Shares(0),  # the book shows the remainder only
        remaining=Shares(o.shares_remaining),
        placed_at=None,
    )


def wire_order_of(o: BookOrder) -> WireOrder:
    return WireOrder(
        tx_id=o.intent, account_id=o.owner, limit_yes_price=yes_price_of(o.side, o.price),
        shares_remaining=o.remaining, side=side_to_wire(o.side), action=WIRE_ACTION_BUY,
    )


def decode_book_snapshot(b: bytes) -> list[WireOrder]:
    """clob.BookSnapshot {1 bids, 2 asks}: every order, bids first."""
    return [decode_order_detail(_bytes(v)) for num, v in fields(b) if num in (1, 2)]


def encode_book_snapshot(orders: list[WireOrder]) -> bytes:
    bids = b"".join(enc_bytes(1, encode_order_detail(o)) for o in orders if o.side == WIRE_SIDE_YES)
    asks = b"".join(enc_bytes(2, encode_order_detail(o)) for o in orders if o.side != WIRE_SIDE_YES)
    return bids + asks


def _bytes(v: int | bytes) -> bytes:
    if not isinstance(v, bytes):
        raise WireError("expected a message field")
    return v


@_only_wire_errors
def decode_book(
    market: MarketId, body: bytes, read_at: datetime, owner_of: Callable[[str], str] | None = None,
    headers: Mapping[str, str] | None = None,
) -> Book:
    """A whole GetBook gRPC-web reply -> Book. `owner_of` maps each owner to 0.0.x form (R99) before any compare."""
    payload = reply_payload(body, headers)
    orders = tuple(
        book_order_of(o, owner_of(o.account_id) if owner_of else o.account_id) for o in decode_book_snapshot(payload)
    )
    return Book(market=market, orders=orders, read_at=read_at)


def reply_payload(body: bytes, headers: Mapping[str, str] | None = None) -> bytes:
    """The one data frame of a unary reply. The gRPC status may come in the HTTP headers (a trailers-only reply:
    HTTP 200, empty body) or in the trailer frame. Any nonzero status raises WireError; a reply with no status in
    either place also raises (it is never read as OK)."""
    data, trailers = unframe(body)
    statuses = [st for st in ((headers or {}).get("grpc-status"), trailers.get("grpc-status")) if st is not None]
    if not statuses:
        raise WireError("no grpc-status in the headers or the trailers")
    bad = next((st for st in statuses if st != "0"), None)
    if bad is not None:
        message = (headers or {}).get("grpc-message") or trailers.get("grpc-message", "")
        raise WireError(f"grpc-status {bad}: {message[:120]}")
    if len(data) > 1:
        raise WireError("more than one data frame in a unary reply")
    return data[0] if data else b""


# --- GetUserPortfolio -----------------------------------------------------------------------


def encode_portfolio_request(evm_address: str, net: str) -> bytes:
    """api.UserPortfolioRequest {1 evm_address (40 hex, no 0x), 2 net}."""
    addr = evm_address.lower().removeprefix("0x")
    return enc_str(1, addr) + enc_str(2, net)


def decode_portfolio_request(b: bytes) -> tuple[str, str]:
    addr, net = "", ""
    for num, v in fields(b):
        if num == 1:
            addr = _str(v)
        elif num == 2:
            net = _str(v)
    return addr, net


@dataclass(frozen=True)
class WireIntent:
    """PredictionIntentResponse {1 tx_id, 3 market_id, 5 account_id, 9 side, 10 action, 11 limit_yes_price,
    12 qty_shares, 15 shares_filled} (the fields we use; research 07 [E])."""

    tx_id: str
    market_id: str
    account_id: str
    side: int
    action: int
    limit_yes_price: int
    qty_shares: int
    shares_filled: int


def encode_intent(w: WireIntent) -> bytes:
    return (
        enc_str(1, w.tx_id) + enc_str(3, w.market_id) + enc_str(5, w.account_id) + enc_int(9, w.side)
        + enc_int(10, w.action) + enc_int(11, w.limit_yes_price) + enc_int(12, w.qty_shares)
        + enc_int(15, w.shares_filled)
    )


def decode_intent(b: bytes) -> WireIntent:
    vals: dict[int, int | bytes] = {}
    for num, v in fields(b):
        vals[num] = v
    return WireIntent(
        tx_id=_str(vals.get(1, b"")), market_id=_str(vals.get(3, b"")), account_id=_str(vals.get(5, b"")),
        side=_int(vals.get(9, 0)), action=_int(vals.get(10, 0)), limit_yes_price=_int(vals.get(11, 0)),
        qty_shares=_int(vals.get(12, 0)), shares_filled=_int(vals.get(15, 0)),
    )


def _map_entry(key: str, value: bytes) -> bytes:
    return enc_str(1, key) + enc_bytes(2, value)


def _decode_map_entry(b: bytes) -> tuple[str, bytes]:
    key, value = "", b""
    for num, v in fields(b):
        if num == 1:
            key = _str(v)
        elif num == 2:
            value = _bytes(v)
    return key, value


def encode_portfolio(positions: dict[str, tuple[int, int]], intents: list[WireIntent]) -> bytes:
    """api.UserPortfolioResponse {1 positions map<market, PositionInfo{1 Position{1 market_id, 3 yes, 4 no}}>,
    2 open_prediction_intents map<market, PredictionIntents{1 repeated PredictionIntentResponse}>}."""
    out = b""
    for m, (yes, no) in sorted(positions.items()):
        position = enc_str(1, m) + enc_int(3, yes) + enc_int(4, no)
        out += enc_bytes(1, _map_entry(m, enc_bytes(1, position)))
    by_market: dict[str, list[WireIntent]] = {}
    for w in intents:
        by_market.setdefault(w.market_id, []).append(w)
    for m, ws in sorted(by_market.items()):
        out += enc_bytes(2, _map_entry(m, b"".join(enc_bytes(1, encode_intent(w)) for w in ws)))
    return out


@_only_wire_errors
def decode_portfolio(body: bytes, headers: Mapping[str, str] | None = None) -> Portfolio:
    """A whole GetUserPortfolio reply -> Portfolio (micro-shares, R129). Intents carry size = qty_shares and
    filled = shares_filled; price = paid for the side bought.

    [H] The NO-position field (Position field 4; the message definition comes from research 07, decoded from the
    venue's public front end) is not proven by any offline source; only a real NO position can
    prove it. A wrong field reads NO as 0: a NO fill then shows no growth and R128 HALTs (fails closed;
    test_wrong_no_field_fails_closed)."""
    payload = reply_payload(body, headers)
    positions: dict[PrismKey, Shares] = {}
    intents: list[BookOrder] = []
    for num, v in fields(payload):
        if num == 1:
            market, info = _decode_map_entry(_bytes(v))
            yes = no = 0
            for n2, v2 in fields(info):
                if n2 == 1:
                    for n3, v3 in fields(_bytes(v2)):
                        if n3 == 3:
                            yes = _int(v3)
                        elif n3 == 4:
                            no = _int(v3)
            positions[PrismKey(MarketId(market), "YES")] = Shares(yes)
            positions[PrismKey(MarketId(market), "NO")] = Shares(no)
        elif num == 2:
            market, lst = _decode_map_entry(_bytes(v))
            for n2, v2 in fields(lst):
                if n2 != 1:
                    continue
                w = decode_intent(_bytes(v2))
                side = _wire_side(w.side, w.action)
                intents.append(BookOrder(
                    intent=IntentId(w.tx_id), owner=w.account_id, side=side,
                    price=yes_price_of(side, Micros(w.limit_yes_price)), size=Shares(w.qty_shares),
                    filled=Shares(w.shares_filled), remaining=Shares(max(0, w.qty_shares - w.shares_filled)),
                    placed_at=None,
                ))
    return Portfolio(open_intents=tuple(intents), positions=positions, read_ok=True)


# --- GetMarkets -----------------------------------------------------------------------------
# api.MarketResponse {1 market_id, 3 statement, 4 is_paused, 11 rules, 12 closes_at} [E field numbers].
# [H] closes_at's wire type was not recorded: this decoder accepts a varint (Unix seconds, or ms when large)
# or an ISO 8601 string. A GetMarkets fixture would settle it (not captured for R111).


def encode_markets_request(limit: int, offset: int) -> bytes:
    return enc_int(1, limit) + enc_int(2, offset)


def encode_markets(markets: list[PrismMarket]) -> bytes:
    out = b""
    for m in markets:
        msg = (
            enc_str(1, m.market) + enc_str(3, m.title) + enc_str(11, m.rules_text)
            + enc_int(12, int(m.closes_at.timestamp()))
        )
        out += enc_bytes(1, msg)
    return out


_GO_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(?:\.(\d+))? ([+-]\d{4})(?: \S+)?")


def _closes_at(v: int | bytes) -> datetime:
    """Unix seconds or ms, ISO text, or Go time text ("2026-12-16 18:00:00 +0000 UTC", the form of the recorded
    live reply, R111): the live wire sends field 12 as Go's Time.String."""
    if isinstance(v, int):
        return datetime.fromtimestamp(v / 1000 if v > 10**11 else v, UTC)
    text = _str(v).strip()
    go = _GO_TIME.fullmatch(text)
    if go:
        day, clock, frac, zone = go.groups()
        micro = (frac or "0")[:6].ljust(6, "0")
        return datetime.strptime(f"{day} {clock}.{micro} {zone}", "%Y-%m-%d %H:%M:%S.%f %z").astimezone(UTC)
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


@_only_wire_errors
def decode_markets(body: bytes, tick: Micros, headers: Mapping[str, str] | None = None) -> list[PrismMarket]:
    """Open markets only (is_paused false). The wire carries no tick: every market gets `tick` [I]."""
    out: list[PrismMarket] = []
    for num, v in fields(reply_payload(body, headers)):
        if num != 1:
            continue
        vals: dict[int, int | bytes] = {}
        for n2, v2 in fields(_bytes(v)):
            vals[n2] = v2
        if _int(vals.get(4, 0)):
            continue
        if 12 not in vals:
            continue
        out.append(PrismMarket(
            market=MarketId(_str(vals.get(1, b""))), title=_str(vals.get(3, b"")),
            rules_text=_str(vals.get(11, b"")), closes_at=_closes_at(vals[12]), tick=tick,
        ))
    return out


# --- api.StdResponse {1 message, 2 error_code} [E] ------------------------------------------


@dataclass(frozen=True)
class StdResponse:
    message: str
    error_code: int


def encode_std(message: str = "", error_code: int = 0) -> bytes:
    return enc_str(1, message) + enc_int(2, error_code)


@_only_wire_errors
def decode_std(payload: bytes) -> StdResponse:
    message, code = "", 0
    for num, v in fields(payload):
        if num == 1:
            message = _str(v)
        elif num == 2:
            code = _int(v)
            if code >= 1 << 63:
                code -= 1 << 64  # int32 negatives
    return StdResponse(message=message, error_code=code)


def grpc_body(payload: bytes, status: int = 0, message: str = "") -> bytes:
    """A whole unary gRPC-web reply body: one data frame then the trailer frame."""
    return frame(payload) + trailer_frame(status, message)


# --- order request shapes (names from the research [E]; encodings [H], ticket 03w) ----------


class OrderNotSent(Exception):
    """Known: nothing left this host (the request was never built or never connected)."""


class WireFactsMissing(OrderNotSent):
    """The real place, cancel or login encoding is not built yet (ticket 03w). Names the missing facts."""


@dataclass(frozen=True)
class PlaceFields:
    """CreatePredictionIntent inputs we know by name (research 01, 07). `limit_yes_price` is the YES price on
    both sides; `qty_shares` is micro-shares (R129). Field numbers, deadline, collateral cap, verifying contract
    and the signature are 03w facts."""

    tx_id: str  # our client-made UUIDv7 (R16)
    market_id: str
    side: int  # 0 YES, 1 NO
    action: int  # 0 BUY
    limit_yes_price: int
    qty_shares: int
    account_id: str
    evm_address: str  # 40 hex, no 0x
    net: str


@dataclass(frozen=True)
class CancelFields:
    """CancelOrderRequest {1 market_id, 2 tx_id, 3 net, 4 account_id, 5 sig, 6 public_key, 7 key_type} [E names];
    sig, public_key and key_type are 03w facts."""

    market_id: str
    tx_id: str
    net: str
    account_id: str


class OrderWire(Protocol):
    requires_login: bool  # True: a place without a JWT is refused before it is built or signed (R123)

    def challenge_request(self, account_id: str, net: str) -> bytes: ...
    def verify_request(self, challenge: str, signature: bytes, account_id: str, net: str) -> bytes: ...
    def place_request(self, f: PlaceFields) -> bytes: ...
    def cancel_request(self, f: CancelFields) -> bytes: ...
