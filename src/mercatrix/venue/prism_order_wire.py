"""The real Prism order wire: protobuf encodings of the login, CreatePredictionIntent and CancelPredictionIntent
requests, signed through the AllowlistSigner. Lane 1, ticket 03w. Built from the sanitized fact sheet only [E].

This module holds no key. `PrismOrderWire` asks the signer for each signature; the signer builds the signed
message from the fields itself (prism_sig), so what leaves this module is what the signer checked.
The encoders and decoders are plain functions so FakePrism reads the same layout the real wire writes.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mercatrix.domain import MICROS_PER_UNIT
from mercatrix.venue import prism_sig as ps
from mercatrix.venue import prism_wire as w
from mercatrix.venue.prism_wire import CancelFields, OrderNotSent, PlaceFields

if TYPE_CHECKING:
    from mercatrix.venue.signer import AllowlistSigner

SIGNING_SCHEME = 2  # field 11 of the place request and field 7 of the cancel request [E]
CHAIN_ID = 295  # Hedera mainnet [E]
DEFAULT_TTL_S = 900  # order authorization lifetime [I]: a crashed agent leaves no order alive past this


def collateral_cap(side: int, limit_yes_price: int, qty_shares: int) -> int:
    """USDC base units (6 decimals) the order can lock: shares x price paid, rounded up so the cap never
    undercuts the fill. Raises OrderNotSent for a price outside (0, 1) or a size at zero."""
    if not 0 < limit_yes_price < MICROS_PER_UNIT or qty_shares <= 0 or side not in (w.WIRE_SIDE_YES, w.WIRE_SIDE_NO):
        raise OrderNotSent("order price, side or size is out of range; nothing signed")
    # [I] NO pays 1 - yes price per share (our own price convention, R129); the fact sheet shows only side 0.
    paid = limit_yes_price if side == w.WIRE_SIDE_YES else MICROS_PER_UNIT - limit_yes_price
    return -(-qty_shares * paid // MICROS_PER_UNIT)


# --- messages -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlaceRequest:
    """CreatePredictionIntent as sent (fact sheet 3). Fields 4, 6, 7 and 12 are never sent."""

    tx_id: str
    net: str
    market_id: str
    account_id: str
    signature: str  # base64
    public_key: str  # hex
    evm_address: str
    version: int
    chain_id: int
    verifying_contract: str
    side: int
    action: int
    limit_yes_price: int
    qty_shares: int
    collateral_cap: int
    deadline: int


def encode_place_request(r: PlaceRequest) -> bytes:
    return (
        w.enc_str(1, r.tx_id) + w.enc_str(2, r.net) + w.enc_str(3, r.market_id) + w.enc_str(5, r.account_id)
        + w.enc_str(8, r.signature) + w.enc_str(9, r.public_key) + w.enc_str(10, r.evm_address)
        + w.enc_int(11, r.version) + w.enc_int(13, r.chain_id) + w.enc_str(14, r.verifying_contract)
        + w.enc_int(15, r.side) + w.enc_int(16, r.action) + w.enc_int(17, r.limit_yes_price)
        + w.enc_int(18, r.qty_shares) + w.enc_int(19, r.collateral_cap) + w.enc_int(20, r.deadline)
    )


def _s(v: int | bytes | None) -> str:
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else ""


def _i(v: int | bytes | None) -> int:
    return v if isinstance(v, int) else 0


def decode_place_request(b: bytes) -> PlaceRequest:
    v = dict(w.fields(b))
    return PlaceRequest(
        tx_id=_s(v.get(1)), net=_s(v.get(2)), market_id=_s(v.get(3)), account_id=_s(v.get(5)),
        signature=_s(v.get(8)), public_key=_s(v.get(9)), evm_address=_s(v.get(10)), version=_i(v.get(11)),
        chain_id=_i(v.get(13)), verifying_contract=_s(v.get(14)), side=_i(v.get(15)), action=_i(v.get(16)),
        limit_yes_price=_i(v.get(17)), qty_shares=_i(v.get(18)), collateral_cap=_i(v.get(19)),
        deadline=_i(v.get(20)),
    )


def place_fields_of(r: PlaceRequest) -> PlaceFields:
    return PlaceFields(tx_id=r.tx_id, market_id=r.market_id, side=r.side, action=r.action,
                       limit_yes_price=r.limit_yes_price, qty_shares=r.qty_shares, account_id=r.account_id,
                       evm_address=r.evm_address, net=r.net)


@dataclass(frozen=True)
class CancelRequest:
    market_id: str
    tx_id: str
    net: str
    account_id: str
    signature: str  # base64
    public_key: str  # hex
    scheme: int


def encode_cancel_request(r: CancelRequest) -> bytes:
    return (w.enc_str(1, r.market_id) + w.enc_str(2, r.tx_id) + w.enc_str(3, r.net) + w.enc_str(4, r.account_id)
            + w.enc_str(5, r.signature) + w.enc_str(6, r.public_key) + w.enc_int(7, r.scheme))


def decode_cancel_request(b: bytes) -> CancelRequest:
    v = dict(w.fields(b))
    return CancelRequest(market_id=_s(v.get(1)), tx_id=_s(v.get(2)), net=_s(v.get(3)), account_id=_s(v.get(4)),
                         signature=_s(v.get(5)), public_key=_s(v.get(6)), scheme=_i(v.get(7)))


def encode_challenge_request(account_id: str, net: str) -> bytes:
    return w.enc_str(1, account_id) + w.enc_str(2, net)


@dataclass(frozen=True)
class VerifyRequest:
    signature: str  # base64
    challenge: str
    challenge_request: bytes


def encode_verify_request(signature_b64: str, challenge: str, account_id: str, net: str) -> bytes:
    return (w.enc_str(1, signature_b64) + w.enc_str(2, challenge)
            + w.enc_bytes(3, encode_challenge_request(account_id, net)))


def decode_verify_request(b: bytes) -> VerifyRequest:
    v = dict(w.fields(b))
    raw = v.get(3)
    return VerifyRequest(signature=_s(v.get(1)), challenge=_s(v.get(2)),
                         challenge_request=raw if isinstance(raw, bytes) else b"")


# --- the real wire ------------------------------------------------------------------------------


class PrismOrderWire:
    """OrderWire for LIVE: every signature comes from the AllowlistSigner; nothing here holds a key."""

    def __init__(self, signer: AllowlistSigner, verifying_contract: str,
                 clock: Callable[[], float] = time.time, ttl_s: int = DEFAULT_TTL_S,
                 requires_login: bool = True) -> None:
        self.requires_login = requires_login  # make_venue never turns this off; tests that skip login may
        self._signer = signer
        self._contract = verifying_contract
        self._clock = clock
        self._ttl_s = ttl_s

    def challenge_request(self, account_id: str, net: str) -> bytes:
        return encode_challenge_request(account_id, net)

    def verify_request(self, challenge: str, signature: bytes, account_id: str, net: str) -> bytes:
        return encode_verify_request(base64.b64encode(signature).decode("ascii"), challenge, account_id, net)

    def place_request(self, f: PlaceFields) -> bytes:
        from mercatrix.venue.signer import SignRefused, SignRequest

        try:
            public_key, signer_address = self._signer.prism_identity()
            if f.evm_address.lower().removeprefix("0x") != signer_address:
                raise OrderNotSent("order: the account EVM address is not the signing key's address; nothing signed")
            cap = collateral_cap(f.side, f.limit_yes_price, f.qty_shares)
            auth = ps.OrderAuth(
                version=SIGNING_SCHEME, chain_id=CHAIN_ID, verifying_contract=self._contract, signer=signer_address,
                market_id=f.market_id, tx_id=f.tx_id, side=f.side, action=f.action,
                limit_yes_price=f.limit_yes_price, qty_shares=f.qty_shares, collateral_cap=cap,
                deadline=int(self._clock()) + self._ttl_s,
            )
            sig = self._signer.sign(SignRequest("prism_order_intent", self._contract, ps.order_words(auth), None))
        except SignRefused as e:
            raise OrderNotSent(f"order signature refused: {e}") from None
        except ValueError:  # a tx_id or market_id that is not a UUID
            raise OrderNotSent("order: tx_id or market_id is not a UUID; nothing signed") from None
        return encode_place_request(PlaceRequest(
            tx_id=f.tx_id, net=f.net, market_id=f.market_id, account_id=f.account_id,
            signature=base64.b64encode(sig).decode("ascii"), public_key=public_key, evm_address=signer_address,
            version=auth.version, chain_id=auth.chain_id, verifying_contract=self._contract, side=f.side,
            action=f.action, limit_yes_price=f.limit_yes_price, qty_shares=f.qty_shares, collateral_cap=cap,
            deadline=auth.deadline,
        ))

    def cancel_request(self, f: CancelFields) -> bytes:
        from mercatrix.venue.signer import SignRefused, SignRequest

        try:
            public_key, _ = self._signer.prism_identity()
            sig = self._signer.sign(SignRequest("prism_cancel_intent", "prism", f.tx_id.encode("utf-8"), None))
        except SignRefused as e:
            raise OrderNotSent(f"cancel signature refused: {e}") from None
        return encode_cancel_request(CancelRequest(
            market_id=f.market_id, tx_id=f.tx_id, net=f.net, account_id=f.account_id,
            signature=base64.b64encode(sig).decode("ascii"), public_key=public_key, scheme=SIGNING_SCHEME,
        ))
