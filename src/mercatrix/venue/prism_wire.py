"""gRPC-web framing and hand-written protobuf codec. Pure. Lane 1, ticket 3."""

from __future__ import annotations

from datetime import datetime

from mercatrix.domain import IntentId

STUB = True


def frame(message: bytes) -> bytes:
    """0x00 flag + 4-byte length + protobuf."""
    return b""


def unframe(body: bytes) -> tuple[list[bytes], dict[str, str]]:
    """Data frames and trailers (grpc-status)."""
    return [], {}


def uuid7_time(intent: IntentId, now: datetime) -> datetime | None:
    """Creation time from a UUIDv7 id: first 48 bits = Unix ms; version nibble 7.
    None if not UUIDv7 or the time is after `now`."""
    return None
