"""AccountNormalizer (E6): maps a book owner to the 0.0.x form before any compare. Lane 1, ticket 3."""

from __future__ import annotations

STUB = True


class AccountNormalizer:
    """EVM -> 0.0.x via the mirror node, cached; 0.0.x passes through."""

    def __init__(self, mirror_base_url: str, timeout_s: float) -> None:
        self.mirror_base_url = mirror_base_url
        self.timeout_s = timeout_s

    def to_account_id(self, owner: str) -> str:
        return owner
