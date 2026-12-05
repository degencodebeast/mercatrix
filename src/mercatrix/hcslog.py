"""Record logs: one RecordLog protocol, HcsLog (LIVE, ticket 5) and JsonlLog (PAPER, ticket 1b).
Both write the bytes of mercatrix.records.encode. Lane 1."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.venue.chain import Chain

STUB = True


@dataclass(frozen=True)
class HcsReceipt:
    sequence: int
    status: Literal["SUCCESS", "FAILED", "UNKNOWN"]


class RecordLog(Protocol):
    def commit_policy(self, p: Policy, policy_hash_hex: str, run_id: str) -> HcsReceipt: ...
    def commit_identity(self, uaid: str) -> HcsReceipt: ...
    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt: ...
    def latest_config_hash(self) -> str | None: ...
    def last_sequence(self) -> int | None: ...


_NOT_SENT = HcsReceipt(sequence=0, status="FAILED")


class JsonlLog:
    """PAPER: one JSONL line per record, local sequence. Stub: writes nothing."""

    def __init__(self, path: str) -> None:
        self.path = path

    def commit_policy(self, p: Policy, policy_hash_hex: str, run_id: str) -> HcsReceipt:
        return _NOT_SENT

    def commit_identity(self, uaid: str) -> HcsReceipt:
        return _NOT_SENT

    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt:
        return _NOT_SENT

    def latest_config_hash(self) -> str | None:
        return None

    def last_sequence(self) -> int | None:
        return None


class HcsLog:
    """LIVE: owner of the topic writes. Stub: writes nothing."""

    def __init__(self, topic_id: str, chain: Chain) -> None:
        self.topic_id = topic_id
        self.chain = chain

    def commit_policy(self, p: Policy, policy_hash_hex: str, run_id: str) -> HcsReceipt:
        return _NOT_SENT

    def commit_identity(self, uaid: str) -> HcsReceipt:
        return _NOT_SENT

    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt:
        return _NOT_SENT

    def latest_config_hash(self) -> str | None:
        return None

    def last_sequence(self) -> int | None:
        return None


def make_record_log(p: Policy, chain: Chain | None, topic_id: str | None, jsonl_path: str) -> RecordLog:
    """HcsLog in LIVE, JsonlLog in PAPER."""
    if p.mode == "LIVE":
        if chain is None or not topic_id:
            raise ValueError("LIVE record log needs a chain and a topic id")
        return HcsLog(topic_id, chain)
    return JsonlLog(jsonl_path)


def _record_logs_conform(h: HcsLog, j: JsonlLog) -> list[RecordLog]:  # mypy proves both satisfy RecordLog
    return [h, j]
