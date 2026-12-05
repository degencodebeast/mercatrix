"""Secrets (R83): env vars only, through this one module. Lane 1.

No `.env` file is read. Secret fields never appear in repr.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from mercatrix.runtime import Mode, Role


class SecretsMissing(Exception):
    """Names the missing variables only, never a value. Raised before any network call."""


@dataclass(frozen=True)
class Secrets:
    role: Role
    hedera_operator_key: str | None = field(default=None, repr=False)  # agent (signer); kit
    anthropic_api_key: str | None = field(default=None, repr=False)  # one key for agent and web
    stop_secret: str | None = field(default=None, repr=False)  # web only (POST /stop)


def load_secrets(role: Role, mode: Mode) -> Secrets:
    """Reads only the env vars that role needs in that mode. Real in 01a step 2."""
    raise NotImplementedError("load_secrets: ticket 01a step 2")
