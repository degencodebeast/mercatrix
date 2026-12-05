"""Secrets (R83): env vars only, through this one module. Lane 1.

No `.env` file is read. Secret fields never appear in repr.
"""

from __future__ import annotations

import os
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


# Env vars each role may read, and which of them LIVE requires. PAPER requires none.
_READS: dict[Role, tuple[str, ...]] = {
    "agent": ("HEDERA_OPERATOR_KEY", "ANTHROPIC_API_KEY"),
    "web": ("ANTHROPIC_API_KEY", "STOP_SECRET"),
    "kit": ("HEDERA_OPERATOR_KEY",),
}
_LIVE_REQUIRES: dict[Role, tuple[str, ...]] = _READS


def load_secrets(role: Role, mode: Mode) -> Secrets:
    """Reads only the env vars that role needs in that mode; an empty value counts as missing.

    LIVE: any required var missing -> SecretsMissing (names only), before any network call.
    PAPER: none required; ANTHROPIC_API_KEY and STOP_SECRET are used if present.
    """
    # PAPER loads no key and does not even look up its name (gate 06 F3, F-06-1)
    names = tuple(n for n in _READS[role] if not (mode == "PAPER" and n == "HEDERA_OPERATOR_KEY"))
    values: dict[str, str | None] = {name: os.environ.get(name) or None for name in names}
    if mode == "LIVE":
        missing = sorted(n for n in _LIVE_REQUIRES[role] if values[n] is None)
        if missing:
            raise SecretsMissing(f"missing secret env vars for {role} in LIVE: {', '.join(missing)}")
    return Secrets(
        role=role,
        hedera_operator_key=values.get("HEDERA_OPERATOR_KEY"),
        anthropic_api_key=values.get("ANTHROPIC_API_KEY"),
        stop_secret=values.get("STOP_SECRET"),
    )
