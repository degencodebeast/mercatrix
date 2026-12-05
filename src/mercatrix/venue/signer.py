"""The ONLY holder of the private key. Deny by default. Lane 1, ticket 3."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from mercatrix.domain import Usd
from mercatrix.secrets import Secrets

STUB = True

TxKind = Literal["token_approve_usdc", "contract_call_prism", "topic_message_submit", "prism_login_challenge"]


class SignRefused(Exception):
    """No key text in the message."""


@dataclass(frozen=True)
class SignRequest:
    kind: TxKind
    target: str  # token id / contract id / topic id; must match the allowlist entry
    body: bytes
    amount_usd: Usd | None  # approve only: must equal Policy.capital_cap_usd


class AllowlistSigner:
    """Signs only the four kinds above, each with a fixed target. Stub: refuses everything."""

    def __init__(self, secrets: Secrets, allow: dict[TxKind, str], cap: Usd) -> None:
        self._secrets = secrets  # key from Secrets (R83), never an env read
        self.allow = dict(allow)
        self.cap = cap

    def sign(self, req: SignRequest) -> bytes:
        raise SignRefused("stub signer refuses every request")
