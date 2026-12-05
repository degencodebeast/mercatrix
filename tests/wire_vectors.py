"""The public throwaway test vector for the Prism order wire (fact sheet section 7). The key is derived from a
public seed at run time, was never funded and is never stored. All hex values below are public hashes."""

from __future__ import annotations

import base64

from hiero_sdk_python import PrivateKey

from mercatrix.domain import Usd
from mercatrix.secrets import Secrets
from mercatrix.venue.prism_sig import keccak256
from mercatrix.venue.signer import AllowlistSigner, TxKind

SEED = "mercatrix prism wire test vector, throwaway, never funded"
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141  # secp256k1 group order
D = (int.from_bytes(keccak256(SEED.encode()), "big") % (N - 1)) + 1

PUBLIC_KEY_HEX = "0369bc4becfa65785c7666eda6ac0b4d6f75415f2f02e0e68abe02f8fb7c2c956d"
EVM_ADDRESS = "900e58936b2e4e2517560ad87d5061af1c344672"
CONTRACT_HEX = "0000000000000000000000000000000000a6f747"  # long-zero address of 0.0.10942279
MARKET = "00000000-0000-7000-8000-000000000001"
TX = "00000000-0000-7000-8000-000000000002"
DEADLINE = 1765000000
TYPE_HASH = "80375c17a1e8913685be466f62cd64ccb10dc2923fbae5bbdf53cd5b6d61b943"
STRUCT_HASH = "d3e0fe04d4c8bb9459a9de22647a10ad940a4e9b1572b2e63c62ccfab077abcf"
ORDER_TEXT = "0+D+BNTIu5RZqd4iZHoQrZQKTpsVcrLmPGLM+rB3q88="
ORDER_MESSAGE_HEX = (
    "19486564657261205369676e6564204d6573736167653a0a3434302b442b424e54497535525a716434695a486f51725a514b5470735663"
    "724c6d50474c4d2b7242337138383d"
)
KNOWN_SIGNATURE_B64 = "8TG+QNUWYL8U3abpvFti9RGd0b4bTcfBmT6BiNd2cDxAzXiUFvPF/RvD/kHxP5IVfM5wMFRDl8UOQzBMJBsP2w=="
CANCEL_TEXT = "8beiYTU8ODcQyXB1rXlP1OH5bSmBzEsOkjoE+PzJJ+Y="
CANCEL_CALLDATA_HEX = "40526e470000000000000000000000000000000000000000000070008000000000000002"
LOGIN_CHALLENGE = "123456789012345678"
LOGIN_TEXT = "O2TY17cFXz8CRXarL31YKDxk0IFdzHeM6uTiJD1uO04="

ACCOUNT = "0.0.1001"
CLOCK_NOW = 1764999000  # before DEADLINE (fixed clock: the vector deadline is in the past today)
ALLOW: dict[TxKind, str] = {
    "token_approve_usdc": "0.0.456858",
    "contract_call_prism": "0.0.10942279",
    "topic_message_submit": "0.0.11735488",
    "prism_login_challenge": "prism",
    "prism_order_intent": CONTRACT_HEX,
    "prism_cancel_intent": "prism",
}


def private_key() -> PrivateKey:
    return PrivateKey.from_string_ecdsa(f"{D:064x}")


CAP = Usd(4.0)


def vector_signer(cap: Usd = CAP, clock_now: int = CLOCK_NOW) -> AllowlistSigner:
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=f"{D:064x}"), dict(ALLOW), cap,
                           key_type="ECDSA_SECP256K1", account_id=ACCOUNT, clock=lambda: float(clock_now))


def b64d(s: str) -> bytes:
    return base64.b64decode(s, validate=True)
