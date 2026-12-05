"""Record logs: one RecordLog protocol, HcsLog (LIVE, ticket 5) and JsonlLog (PAPER, ticket 1b).
Both write the bytes of mercatrix.records.encode. Lane 1."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, cast

from mercatrix.records import (
    MAX_RECORD_BYTES,
    ConfigRecord,
    IdentityRecord,
    RecordTooLarge,
    config_summary,
    decode,
    encode,
    run_ref,
)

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


_LINE_HEAD = b'{"seq":'
_LINE_MID = b',"rec":'


def _complete_part(raw: bytes) -> bytes:
    """The bytes up to and including the last newline. A final line with no newline is a torn write
    (a crash mid-line): it never became a record. Every line before it must be whole."""
    return raw[: raw.rfind(b"\n") + 1]


def read_paper_log(path: str) -> list[tuple[int, bytes]]:
    """(seq, record bytes) per complete line of a PAPER log, in file order. A missing file is an empty
    log; a torn final line is left out; a malformed complete line raises ValueError."""
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return []
    out: list[tuple[int, bytes]] = []
    for line in _complete_part(raw).splitlines():
        if not line:
            continue
        mid = line.find(_LINE_MID)
        if not line.startswith(_LINE_HEAD) or mid < 0 or not line.endswith(b"}"):
            raise ValueError("not a PAPER log line")
        out.append((int(line[len(_LINE_HEAD) : mid]), line[mid + len(_LINE_MID) : -1]))
    return out


class JsonlLog:
    """PAPER (R102): one JSONL line per record, `{"seq":N,"rec":<record bytes>}`, with a local sequence
    that continues across restarts. The record bytes are the HCS message bytes, verbatim, and pass the
    same kind and size checks. No HCS write: this class holds no chain.

    `uaid` is the run's agent id (PAPER: `uaid:paper:<run_id>`), given once at construction (Q-01b-1);
    the `config` record's `id` is its short ref (R48). Readers use read_paper_log and need no uaid."""

    def __init__(self, path: str, uaid: str) -> None:
        self.path = path
        self.uaid = uaid
        self._run: tuple[str, str] | None = None  # (policy hash, run id) of this log's config record
        lines = read_paper_log(path)  # raises on a malformed complete line, before the file is touched
        self._cut_torn_tail()
        self._seq = lines[-1][0] if lines else 0
        self._config_hash: str | None = None
        for _, rec in lines:
            fields = decode(rec).fields
            if fields.get("k") == "config":
                self._config_hash = cast(str, fields["ph"])

    def _cut_torn_tail(self) -> None:
        """A restart after a crash mid-write: cut the torn final line, so the next line starts clean."""
        try:
            raw = Path(self.path).read_bytes()
        except FileNotFoundError:
            return
        keep = len(_complete_part(raw))
        if keep < len(raw):
            os.truncate(self.path, keep)

    def commit_policy(self, p: Policy, policy_hash_hex: str, run_id: str) -> HcsReceipt:
        """The `config` record (R112): full Policy hash, `run`, `ri`, summary, `id` of this log's uaid."""
        rec = encode(ConfigRecord(policy_hash_hex, run_id, config_summary(p)), policy_hash_hex, self.uaid, {})
        receipt = self.submit(rec, p.net_timeout_s)
        self._run = (policy_hash_hex, run_id)
        return receipt

    def commit_identity(self, uaid: str) -> HcsReceipt:
        """The `identity` record, after `config` (R47). Raises if no config record was written."""
        if self._run is None:
            raise RuntimeError("identity record before the config record (R47)")
        h, run_id = self._run
        return self.submit(encode(IdentityRecord(uaid), h, self.uaid, {"ri": run_ref(run_id)}), 8.0)

    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt:
        """Raises UnknownRecordKind or RecordTooLarge (the HCS checks) before it writes."""
        fields = decode(record).fields
        if len(record) >= MAX_RECORD_BYTES:
            raise RecordTooLarge(f"record encodes to {len(record)} bytes (limit < {MAX_RECORD_BYTES})")
        seq = self._seq + 1
        with open(self.path, "ab") as fh:
            fh.write(_LINE_HEAD + str(seq).encode() + _LINE_MID + record + b"}\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._seq = seq
        if fields.get("k") == "config":
            self._config_hash = cast(str, fields["ph"])
        return HcsReceipt(sequence=seq, status="SUCCESS")

    def latest_config_hash(self) -> str | None:
        return self._config_hash

    def last_sequence(self) -> int | None:
        return self._seq or None


class HcsLog:
    """LIVE: owner of the topic writes. Stub: writes nothing."""

    def __init__(self, topic_id: str, chain: Chain, uaid: str) -> None:
        self.topic_id = topic_id
        self.chain = chain
        self.uaid = uaid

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


def make_record_log(p: Policy, chain: Chain | None, topic_id: str | None, jsonl_path: str, uaid: str) -> RecordLog:
    """HcsLog in LIVE, JsonlLog in PAPER. `uaid` is the run's agent id, once per log (Q-01b-1)."""
    if p.mode == "LIVE":
        if chain is None or not topic_id:
            raise ValueError("LIVE record log needs a chain and a topic id")
        return HcsLog(topic_id, chain, uaid)
    return JsonlLog(jsonl_path, uaid)


def _record_logs_conform(h: HcsLog, j: JsonlLog) -> list[RecordLog]:  # mypy proves both satisfy RecordLog
    return [h, j]
