"""One sticky flag for the whole process: Prism answered 403 or 429. After that no Prism request of any kind
leaves this process (reads, login, place, cancel), so a refused account is never hit again. The flag lives in
memory only: it clears when the operator starts a new process, never by a rearm."""

from __future__ import annotations

REFUSAL_STATUSES = frozenset({403, 429})


class VenueRefusal:
    def __init__(self) -> None:
        self.detail: str | None = None  # set once: the first refusal (HTTP status and path only)

    @property
    def refused(self) -> bool:
        return self.detail is not None

    def observe(self, path: str, status: int) -> None:
        if status in REFUSAL_STATUSES and self.detail is None:
            self.detail = f"HTTP {status} from Prism on {path}"
