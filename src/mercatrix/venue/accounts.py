"""AccountNormalizer (E6, R99): maps a book owner to the 0.0.x form before any compare. Lane 1, ticket 3.

0.0.x passes through. A long-zero EVM address (0x + 24 zero hex + the account number) maps locally. Any other
EVM address is looked up once on the mirror node (`GET /api/v1/accounts/<evm>` -> `account`) and cached. A
failed lookup returns the owner unchanged and is not cached, so a later read can map it. The Policy and its hash
never pass through here (R3): Seed accounts stay as written in the TOML.
"""

from __future__ import annotations

import re

import httpx

_ACCOUNT = re.compile(r"^\d+\.\d+\.\d+$")
_EVM = re.compile(r"^(0x)?[0-9a-fA-F]{40}$")


class AccountNormalizer:
    """EVM -> 0.0.x via the mirror node, cached; 0.0.x passes through."""

    def __init__(self, mirror_base_url: str, timeout_s: float, transport: httpx.BaseTransport | None = None) -> None:
        self.mirror_base_url = mirror_base_url
        self.timeout_s = timeout_s
        self._http = httpx.Client(base_url=mirror_base_url.rstrip("/"), timeout=timeout_s, transport=transport)
        self._cache: dict[str, str] = {}

    def to_account_id(self, owner: str) -> str:
        if _ACCOUNT.match(owner) or not _EVM.match(owner):
            return owner
        evm = owner.lower().removeprefix("0x")
        if evm in self._cache:
            return self._cache[evm]
        if evm[:24] == "0" * 24:  # long-zero form: the account number in the last 16 hex
            out = f"0.0.{int(evm[24:], 16)}"
            self._cache[evm] = out
            return out
        try:
            r = self._http.get(f"/api/v1/accounts/0x{evm}")
            account = r.json().get("account") if r.status_code == 200 else None
        except Exception:  # noqa: BLE001 - offline, timeout, bad JSON: all mean unknown
            account = None
        if not isinstance(account, str) or not _ACCOUNT.match(account):
            return owner  # unknown: leave as is; never guess
        self._cache[evm] = account
        return account
