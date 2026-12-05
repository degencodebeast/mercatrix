"""ENSIP-28 owned-account consent: namehash, the EIP-712 `Consent` typed data, its digest, and the raw-digest
sign and recover pair. Lane 1, ticket 18. Pure functions; the AllowlistSigner is the only holder of a key (R9) and
builds the digest itself from the typed data it checked, so a digest is never taken from a caller.

Facts [E research 05, ENSIP-28]: domain `{name "ENS Name Owned Accounts", version "1", chainId}` with no
verifyingContract; chainId is the chain that holds the name's records (Sepolia 11155111); struct
`Consent(bytes32 node, uint256 accountChainId, address account, uint256 expiresAt)`. An EIP-712 signature signs
the digest as it is (no Hedera prefix, no second hash), 65 bytes r||s||v with v 27 or 28. The EIP-712 hash of
the typed data is a different object from a Prism order hash: no shape here passes for a Prism kind.
"""

from __future__ import annotations

import json
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric import utils as asym_utils
from hiero_sdk_python.utils.crypto_utils import keccak256  # type: ignore[import-untyped]

__all__ = [
    "CONSENT_FIELDS", "CONSENT_TYPE", "CONSENT_TYPEHASH", "DOMAIN_FIELDS", "DOMAIN_NAME", "DOMAIN_VERSION",
    "HEDERA_CHAIN_ID", "SECP256K1_N", "SEPOLIA_CHAIN_ID", "consent_digest", "consent_typed_data", "domain_separator",
    "namehash", "parse_typed_data", "recover", "sign_digest", "typed_data_bytes",
]

SEPOLIA_CHAIN_ID = 11155111
HEDERA_CHAIN_ID = 295  # Hedera mainnet EVM chain id [E fact sheet 3]; as the ENSIP-28 accountChainId it is [I], unchecked
DOMAIN_NAME = "ENS Name Owned Accounts"
DOMAIN_VERSION = "1"
DOMAIN_FIELDS: tuple[tuple[str, str], ...] = (("name", "string"), ("version", "string"), ("chainId", "uint256"))
CONSENT_FIELDS: tuple[tuple[str, str], ...] = (
    ("node", "bytes32"), ("accountChainId", "uint256"), ("account", "address"), ("expiresAt", "uint256"),
)
CONSENT_TYPE = "Consent(bytes32 node,uint256 accountChainId,address account,uint256 expiresAt)"
_DOMAIN_TYPE = "EIP712Domain(string name,string version,uint256 chainId)"
CONSENT_TYPEHASH = keccak256(CONSENT_TYPE.encode())
_DOMAIN_TYPEHASH = keccak256(_DOMAIN_TYPE.encode())
SECP256K1_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
      0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def namehash(name: str) -> bytes:
    """ENSIP-1 namehash of a normalized name (the caller normalizes; we only take lower-case ASCII names)."""
    node = bytes(32)
    if name:
        for label in reversed(name.split(".")):
            node = keccak256(node + keccak256(label.encode("ascii")))
    return node


def _word(n: int) -> bytes:
    return n.to_bytes(32, "big")


def domain_separator(chain_id: int) -> bytes:
    return keccak256(_DOMAIN_TYPEHASH + keccak256(DOMAIN_NAME.encode()) + keccak256(DOMAIN_VERSION.encode())
                     + _word(chain_id))


def consent_typed_data(node: bytes, account_chain_id: int, account: str, expires_at: int,
                       chain_id: int = SEPOLIA_CHAIN_ID) -> dict[str, Any]:
    """The eth_signTypedData_v4 object. `account` is 40 hex chars (no 0x)."""
    return {
        "types": {
            "EIP712Domain": [{"name": n, "type": t} for n, t in DOMAIN_FIELDS],
            "Consent": [{"name": n, "type": t} for n, t in CONSENT_FIELDS],
        },
        "primaryType": "Consent",
        "domain": {"name": DOMAIN_NAME, "version": DOMAIN_VERSION, "chainId": chain_id},
        "message": {"node": "0x" + node.hex(), "accountChainId": account_chain_id,
                    "account": "0x" + account.lower(), "expiresAt": expires_at},
    }


def consent_digest(td: dict[str, Any]) -> bytes:
    """keccak256(0x1901 || domainSeparator || hashStruct(Consent)), rebuilt from the field values only."""
    m, d = td["message"], td["domain"]
    struct = keccak256(CONSENT_TYPEHASH + bytes.fromhex(m["node"][2:]) + _word(m["accountChainId"])
                       + bytes(12) + bytes.fromhex(m["account"][2:]) + _word(m["expiresAt"]))
    return keccak256(b"\x19\x01" + domain_separator(d["chainId"]) + struct)


def typed_data_bytes(td: dict[str, Any]) -> bytes:
    """The one canonical JSON form: the signer refuses any other byte form of the same content."""
    return json.dumps(td, sort_keys=True, separators=(",", ":")).encode()


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate key {k!r}")
        out[k] = v
    return out


def parse_typed_data(body: bytes) -> dict[str, Any]:
    """Strict parse: UTF-8 JSON object, no duplicate keys. Raises ValueError."""
    try:
        td = json.loads(body.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError("typed data is not JSON") from e
    if not isinstance(td, dict):
        raise ValueError("typed data must be a JSON object")  # noqa: TRY004
    return td


# --- secp256k1 (verify side, public values only) ---------------------------------------------------------

def _add(a: tuple[int, int] | None, b: tuple[int, int] | None) -> tuple[int, int] | None:
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % SECP256K1_P == 0:
            return None
        lam = 3 * a[0] * a[0] * pow(2 * a[1], -1, SECP256K1_P) % SECP256K1_P
    else:
        lam = (b[1] - a[1]) * pow(b[0] - a[0], -1, SECP256K1_P) % SECP256K1_P
    x = (lam * lam - a[0] - b[0]) % SECP256K1_P
    return x, (lam * (a[0] - x) - a[1]) % SECP256K1_P


def _mul(k: int, pt: tuple[int, int]) -> tuple[int, int] | None:
    out: tuple[int, int] | None = None
    while k:
        if k & 1:
            out = _add(out, pt)
        pt = _add(pt, pt)  # type: ignore[assignment]
        k >>= 1
    return out


def _address(pt: tuple[int, int]) -> str:
    return keccak256(pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big"))[12:].hex()


def recover(digest: bytes, sig: bytes) -> str:
    """The signer address (40 hex, lower case) of a 65-byte r||s||v signature over `digest`. Raises ValueError."""
    if len(digest) != 32 or len(sig) != 65:
        raise ValueError("digest must be 32 bytes and the signature 65 bytes")
    r, s, v = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:64], "big"), sig[64]
    if v in (0, 1):
        v += 27
    if v not in (27, 28) or not (0 < r < SECP256K1_N and 0 < s < SECP256K1_N):
        raise ValueError("bad signature values")
    x = r
    y2 = (pow(x, 3, SECP256K1_P) + 7) % SECP256K1_P
    y = pow(y2, (SECP256K1_P + 1) // 4, SECP256K1_P)
    if y * y % SECP256K1_P != y2:
        raise ValueError("r is not on the curve")
    if (y & 1) != (v - 27):
        y = SECP256K1_P - y
    z = int.from_bytes(digest, "big")
    rinv = pow(r, -1, SECP256K1_N)
    pt = _add(_mul(s * rinv % SECP256K1_N, (x, y)), _mul((-z * rinv) % SECP256K1_N, _G))
    if pt is None:
        raise ValueError("recovery failed")
    return _address(pt)


def sign_digest(private_key: bytes, digest: bytes) -> bytes:
    """Sign a 32-byte digest as it is: low-S, 65 bytes r||s||v (v 27 or 28). The caller owns the key bytes."""
    if len(digest) != 32 or len(private_key) != 32:
        raise ValueError("digest and key must be 32 bytes")
    key = ec.derive_private_key(int.from_bytes(private_key, "big"), ec.SECP256K1())
    r, s = asym_utils.decode_dss_signature(key.sign(digest, ec.ECDSA(asym_utils.Prehashed(hashes.SHA256()))))
    if s > SECP256K1_N // 2:
        s = SECP256K1_N - s
    nums = key.public_key().public_numbers()
    mine = _address((nums.x, nums.y))
    for v in (27, 28):
        sig = r.to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([v])
        if recover(digest, sig) == mine:
            return sig
    raise ValueError("no recovery id matches the key")  # not reachable for a valid signature
