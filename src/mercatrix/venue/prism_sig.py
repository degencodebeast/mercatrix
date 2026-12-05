"""Prism off-chain signature material: the order struct hash, the Hedera signed-message form and the low-S rule.
Lane 1, ticket 03w. Pure functions and no key: the AllowlistSigner is the only holder of a key (R9) and builds
every message it signs from these functions, so the bytes signed are never taken on trust from a caller.

Facts: the sanitized order wire fact sheet, sections 2, 3.1, 3.2 and 4 [E]. The order struct hash is NOT an EIP-712
digest: no domain separator and no 0x1901 prefix. The Hedera prefix form is shared by login, order and cancel.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass

from hiero_sdk_python.utils.crypto_utils import keccak256  # type: ignore[import-untyped]

__all__ = [
    "ORDER_TYPE", "ORDER_WORDS", "OrderAuth", "cancel_message", "hedera_message", "keccak256", "login_message",
    "long_zero_address", "low_s", "order_message", "order_words", "parse_order_words", "signing_text",
    "struct_hash",
]

ORDER_TYPE = (
    "PrismAuthorization(uint8 version,uint256 chainId,address verifyingContract,address signer,uint128 marketId,"
    "uint128 txId,uint8 side,uint8 action,uint256 limitYesPrice,uint256 qtyShares,uint256 collateralCap,"
    "uint64 deadline)"
)
ORDER_WORDS = 12
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_HEDERA_PREFIX = b"\x19Hedera Signed Message:\n"


@dataclass(frozen=True)
class OrderAuth:
    """The twelve struct fields, in type order. Addresses are 40 hex characters (no 0x); ids are UUID strings."""

    version: int
    chain_id: int
    verifying_contract: str
    signer: str
    market_id: str
    tx_id: str
    side: int
    action: int
    limit_yes_price: int
    qty_shares: int
    collateral_cap: int
    deadline: int


# (field name, bit width) in type order: a word that does not fit its width is refused, never truncated.
_WIDTHS: tuple[tuple[str, int], ...] = (
    ("version", 8), ("chain_id", 256), ("verifying_contract", 160), ("signer", 160), ("market_id", 128),
    ("tx_id", 128), ("side", 8), ("action", 8), ("limit_yes_price", 256), ("qty_shares", 256),
    ("collateral_cap", 256), ("deadline", 64),
)


def _uuid_int(u: str) -> int:
    return int(u.replace("-", ""), 16)


def _uuid_str(n: int) -> str:
    h = f"{n:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def order_words(a: OrderAuth) -> bytes:
    """Twelve 32-byte big-endian words in the type order (fact sheet 3.1)."""
    values = (a.version, a.chain_id, int(a.verifying_contract, 16), int(a.signer, 16), _uuid_int(a.market_id),
              _uuid_int(a.tx_id), a.side, a.action, a.limit_yes_price, a.qty_shares, a.collateral_cap, a.deadline)
    return b"".join(v.to_bytes(32, "big") for v in values)


def parse_order_words(body: bytes) -> OrderAuth:
    """The inverse of `order_words`, strict. Raises ValueError (length, or a word out of range for its field)."""
    if len(body) != ORDER_WORDS * 32:
        raise ValueError(f"order body length must be {ORDER_WORDS * 32} bytes")
    vals: list[int] = []
    for i, (name, bits) in enumerate(_WIDTHS):
        v = int.from_bytes(body[i * 32:(i + 1) * 32], "big")
        if v >> bits:
            raise ValueError(f"order word {name} is out of range")
        vals.append(v)
    return OrderAuth(
        version=vals[0], chain_id=vals[1], verifying_contract=f"{vals[2]:040x}", signer=f"{vals[3]:040x}",
        market_id=_uuid_str(vals[4]), tx_id=_uuid_str(vals[5]), side=vals[6], action=vals[7],
        limit_yes_price=vals[8], qty_shares=vals[9], collateral_cap=vals[10], deadline=vals[11],
    )


def struct_hash(words: bytes) -> bytes:
    return keccak256(keccak256(ORDER_TYPE.encode()) + words)


def signing_text(digest: bytes) -> bytes:
    """ASCII of standard base64 with padding (44 bytes for a 32-byte digest)."""
    return base64.b64encode(digest)


def hedera_message(text: bytes) -> bytes:
    return _HEDERA_PREFIX + str(len(text)).encode("ascii") + text


def order_message(words: bytes) -> bytes:
    return hedera_message(signing_text(struct_hash(words)))


def login_message(payload: str) -> bytes:
    return hedera_message(signing_text(keccak256(payload.encode("utf-8"))))


def cancel_message(tx_id: str) -> bytes:
    return hedera_message(signing_text(keccak256(tx_id.encode("utf-8"))))


def long_zero_address(entity_id: str) -> str:
    """The EVM long-zero address (40 hex, no 0x) of a Hedera entity `0.0.N`."""
    shard, realm, num = (int(x) for x in entity_id.split("."))
    return f"{(shard << 96 | realm << 64 | num):040x}"


def low_s(sig: bytes) -> bytes:
    """Raw r||s with S normalized to the lower half of the curve order."""
    r, s = sig[:32], int.from_bytes(sig[32:], "big")
    if s > SECP256K1_N // 2:
        s = SECP256K1_N - s
    return r + s.to_bytes(32, "big")
