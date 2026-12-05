"""Hedera side. Real = hiero-sdk-python 0.3.0 (ticket 3). Signs ONLY through AllowlistSigner. Lane 1."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Protocol

from mercatrix.domain import IntentId, TxId, TxResult, Usd

STUB = True


class Chain(Protocol):
    def approve_usdc(self, amount: Usd) -> TxResult: ...
    def cancel_authorization(self, intent: IntentId) -> TxResult: ...
    def settle_take(self, take_payload: bytes) -> TxResult: ...  # below the cut line
    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]: ...
    def usdc_balance(self) -> Usd: ...
    def usdc_allowance(self) -> Usd: ...
    def hbar_balance(self) -> float: ...
    def key_type(self) -> Literal["ED25519", "ECDSA_SECP256K1"]: ...
    def topic_messages(self, topic: str, after_seq: int | None) -> Sequence[bytes]: ...
    def fee_per_message_hbar(self, topic: str, last_n: int) -> float: ...


_FAILED = TxResult(tx=TxId(""), status="FAILED")


class StubChain:
    """Safe: no write leaves the process; every write FAILED; balances zero."""

    def approve_usdc(self, amount: Usd) -> TxResult:
        return _FAILED

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        return _FAILED

    def settle_take(self, take_payload: bytes) -> TxResult:
        return _FAILED

    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]:
        return _FAILED, None

    def usdc_balance(self) -> Usd:
        return Usd(0.0)

    def usdc_allowance(self) -> Usd:
        return Usd(0.0)

    def hbar_balance(self) -> float:
        return 0.0

    def key_type(self) -> Literal["ED25519", "ECDSA_SECP256K1"]:
        return "ED25519"

    def topic_messages(self, topic: str, after_seq: int | None) -> Sequence[bytes]:
        return []

    def fee_per_message_hbar(self, topic: str, last_n: int) -> float:
        return 0.0
