"""Record logs: one RecordLog protocol, HcsLog (LIVE, ticket 5) and JsonlLog (PAPER, ticket 1b).
Both write the bytes of mercatrix.records.encode. Lane 1."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, cast

from mercatrix.records import (
    MAX_RECORD_BYTES,
    ConfigRecord,
    IdentityRecord,
    RecordTooLarge,
    UnknownRecordKind,
    check_ens_name,
    config_summary,
    decode,
    encode,
    run_ref,
)

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.venue.chain import Chain

STUB = False
_LOG = logging.getLogger(__name__)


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
    def read_error(self) -> str | None: ...  # Q-04b-G: why the topic state is UNKNOWN (a failed read), else None


_NO_RETRY_STATUS = re.compile(r"HTTP (?:403|429)\b")  # MirrorError text: "mirror GET <path> -> HTTP <status>"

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


_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58(data: bytes) -> str:
    """Bitcoin-alphabet Base58, as HCS-14 asks for the AID hash. Leading zero bytes become leading '1'."""
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _BASE58[r] + out
    return "1" * (len(data) - len(data.lstrip(b"\x00"))) + out


# HCS-14 canonical agent data (the six hashed fields). No registry applies to a self-run agent, so "self".
UAID_REGISTRY = "self"
UAID_NAME = "mercatrix"
UAID_VERSION = "1.0.0"
UAID_PROTOCOL = "hybrid"
UAID_SKILLS = (9, 10)  # HCS-14 core skills: 9 Market Intelligence, 10 Transaction Analytics


def uaid_aid(registry: str, name: str, version: str, protocol: str, native_id: str, skills: list[int],
             uid: str = "0", proto: str | None = None) -> str:
    """HCS-14 `uaid:aid`. id = Base58(SHA-384(JSON of the six fields)). The key order is the SDK's fixed order
    (skills, name, nativeId, protocol, registry, version), not sorted: the HOL standards SDK hashes it so, and
    a UAID in another order would not validate against it (gate 05 F1; checked on a published CashETH UAID).
    Parameters follow the standard order uid, registry, proto, nativeId."""
    d = {"skills": sorted(skills), "name": name.strip(), "nativeId": native_id.strip(),
         "protocol": protocol.strip().lower(), "registry": registry.strip().lower(), "version": version.strip()}
    digest = hashlib.sha384(json.dumps(d, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).digest()
    params = [("uid", uid), ("registry", d["registry"])]
    if proto:
        params.append(("proto", proto))
    params.append(("nativeId", d["nativeId"]))
    return f"uaid:aid:{base58(digest)};" + ";".join(f"{k}={v}" for k, v in params)


def compute_uaid(account_id: str, network: Literal["mainnet", "testnet"]) -> str:
    """R48: this agent's HCS-14 Agent ID; nativeId is the CAIP-10 agent account.
    scripts/recompute_uaid.py computes the same value with the standard library alone."""
    return uaid_aid(UAID_REGISTRY, UAID_NAME, UAID_VERSION, UAID_PROTOCOL, f"hedera:{network}:{account_id}",
                    list(UAID_SKILLS), proto=UAID_PROTOCOL)


def _checked_fields(record: bytes) -> dict[str, object]:
    """The HCS checks both logs share: a known kind (UnknownRecordKind) and a size under 1024 (RecordTooLarge)."""
    fields = decode(record).fields
    if len(record) >= MAX_RECORD_BYTES:
        raise RecordTooLarge(f"record encodes to {len(record)} bytes (limit < {MAX_RECORD_BYTES})")
    return fields


_ACTION_KINDS = frozenset({"quote", "reprice", "pull", "take"})


class _HoldGate:
    """R50 (ticket 29): a Hold is logged when its (market, reason code) has no logged Hold yet, or once the Policy
    interval has passed since the last logged Hold of that pair (a heartbeat). Prices, F, gap, USD, the free-text
    reason and the Trading state are not in the key: they drift every tick. Several codes on one market keep
    separate times. A Hold that carries cancels (`rph` cancel) always logs. It, a Quote, Reprice, Pull or Take of a market ends that market's runs of Holds, and a `state`
    record ends every run (F3). A Refuse or any other record does not. Off when `every` is None."""

    def __init__(self, every: timedelta | None) -> None:
        self._every = every
        self._last: dict[tuple[str, object], datetime] = {}

    def skip(self, f: dict[str, object]) -> bool:
        m = f.get("m")
        if self._every is None or f.get("k") != "hold" or not isinstance(m, str) or f.get("rph") == "cancel":
            return False  # R134 F1: a Hold that carries cancels names the cancelled orders; it always logs
        prev = self._last.get(self._key(m, f))
        return prev is not None and self._time(f) - prev < self._every

    def note(self, f: dict[str, object]) -> None:
        """Call after a record was written (or sent)."""
        m = f.get("m")
        k = f.get("k")
        if k == "state":  # F3: a Trading state change ends every market's run of Holds
            self._last.clear()
            return
        if self._every is None or not isinstance(m, str):
            return
        if k == "hold" and f.get("rph") != "cancel":
            self._last[self._key(m, f)] = self._time(f)
        elif k in _ACTION_KINDS or k == "hold":  # a cancel-carrying Hold acts like an action
            for key in [key for key in self._last if key[0] == m]:
                del self._last[key]

    @staticmethod
    def _key(m: str, f: dict[str, object]) -> tuple[str, object]:
        return (m, f.get("code"))

    @staticmethod
    def _time(f: dict[str, object]) -> datetime:
        return datetime.fromisoformat(str(f["t"]))


class _LogBase:
    """What both logs share: the run's `uaid` (given once, Q-01b-1), the `config` then `identity` rule (R47)
    and the Hold filter (R50). A subclass writes the bytes in `submit`."""

    uaid: str

    def __init__(self, uaid: str, hold_every: timedelta | None, ens: str | None = None) -> None:
        self.uaid = uaid
        self.ens = None if ens is None else check_ens_name(ens)  # R136: fails closed at start
        self._run: tuple[str, str] | None = None  # (policy hash, run id) once this log wrote its config record
        self._gate = _HoldGate(hold_every)

    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt:
        raise NotImplementedError

    def commit_policy(self, p: Policy, policy_hash_hex: str, run_id: str) -> HcsReceipt:
        """The `config` record (R112): full Policy hash, `run`, `ri`, summary, `id` of this log's uaid."""
        rec = encode(ConfigRecord(policy_hash_hex, run_id, config_summary(p), self.ens), policy_hash_hex, self.uaid, {})
        receipt = self.submit(rec, p.net_timeout_s)
        if receipt.status == "SUCCESS":
            self._run = (policy_hash_hex, run_id)
        return receipt

    def commit_identity(self, uaid: str) -> HcsReceipt:
        """The `identity` record, after `config` (R47). Raises if no config record was written."""
        if self._run is None:
            raise RuntimeError("identity record before the config record (R47)")
        h, run_id = self._run
        return self.submit(encode(IdentityRecord(uaid), h, self.uaid, {"ri": run_ref(run_id)}), _IDENTITY_TIMEOUT_S)


_IDENTITY_TIMEOUT_S = 8.0


class JsonlLog(_LogBase):
    """PAPER (R102): one JSONL line per record, `{"seq":N,"rec":<record bytes>}`, with a local sequence
    that continues across restarts. The record bytes are the HCS message bytes, verbatim, and pass the
    same kind and size checks. No HCS write: this class holds no chain.

    `uaid` is the run's agent id (PAPER: `uaid:paper:<run_id>`), given once at construction (Q-01b-1);
    the `config` record's `id` is its short ref (R48). Readers use read_paper_log and need no uaid."""

    def __init__(self, path: str, uaid: str, hold_every: timedelta | None = None, *, ens: str | None = None) -> None:
        super().__init__(uaid, hold_every, ens)
        self.path = path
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

    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt:
        """Raises UnknownRecordKind or RecordTooLarge (the HCS checks) before it writes."""
        fields = _checked_fields(record)
        if self._gate.skip(fields):
            return HcsReceipt(sequence=self._seq, status="SUCCESS")
        seq = self._seq + 1
        with open(self.path, "ab") as fh:
            fh.write(_LINE_HEAD + str(seq).encode() + _LINE_MID + record + b"}\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._seq = seq
        self._gate.note(fields)
        if fields.get("k") == "config":
            self._config_hash = cast(str, fields["ph"])
        return HcsReceipt(sequence=seq, status="SUCCESS")

    def latest_config_hash(self) -> str | None:
        return self._config_hash

    def last_sequence(self) -> int | None:
        return self._seq or None

    def read_error(self) -> str | None:
        return None  # a local file read has no UNKNOWN state


class HcsLog(_LogBase):
    """LIVE (R49): the topic owner writes through the Chain port. Every submit reads the receipt status. A FAILED
    or UNKNOWN receipt is logged and counted (`failed`, `unknown`), returned with sequence 0, never raised and
    never retried: a lost record must not block a cancel, and an unknown write may have landed. An exception
    from the chain counts as UNKNOWN. A SUCCESS receipt with no sequence number is also UNKNOWN."""

    def __init__(self, topic_id: str, chain: Chain, uaid: str, hold_every: timedelta | None = None, *,
                 ens: str | None = None) -> None:
        super().__init__(uaid, hold_every, ens)
        self.topic_id = topic_id
        self.chain = chain
        self.failed = 0
        self.unknown = 0
        self._seq: int | None = None
        self._config_hash: str | None = None
        self._loaded = False
        self._read_error: str | None = None
        self._read_refused = False  # the last read failed with HTTP 403 or 429: never retried

    def submit(self, record: bytes, timeout_s: float) -> HcsReceipt:
        """Raises UnknownRecordKind or RecordTooLarge before anything is sent; never for a chain failure."""
        fields = _checked_fields(record)
        if self._gate.skip(fields):
            return HcsReceipt(sequence=self._seq or 0, status="SUCCESS")
        status: Literal["SUCCESS", "FAILED", "UNKNOWN"]
        seq: int | None = None
        try:
            tx, seq = self.chain.hcs_submit(self.topic_id, record, timeout_s)
            status = tx.status
            if status == "SUCCESS" and seq is None:
                status = "UNKNOWN"
        except Exception:  # noqa: BLE001 - any chain failure is an UNKNOWN write, never a raise (R49)
            _LOG.exception("HCS submit raised; the write is UNKNOWN")
            status = "UNKNOWN"
        if status == "SUCCESS" and seq is not None:
            self._seq = seq
            self._gate.note(fields)
            if fields.get("k") == "config":
                self._config_hash = cast(str, fields["ph"])
            return HcsReceipt(sequence=seq, status="SUCCESS")
        if status == "FAILED":
            self.failed += 1
        else:
            self.unknown += 1
            self._gate.note(fields)  # it may have landed: do not repeat a Hold at once
        _LOG.warning("HCS submit of a %s record: receipt %s (failed=%d unknown=%d)", fields.get("k"), status,
                     self.failed, self.unknown)
        return HcsReceipt(sequence=0, status=status)

    def _load(self) -> None:
        """Once: the topic's last sequence and last `config` hash, for a restart. A mirror failure leaves both unknown."""
        if self._loaded:
            return
        self._loaded = True
        try:
            msgs = self.chain.topic_messages(self.topic_id, None)
        except Exception as e:  # noqa: BLE001 - a mirror failure leaves sequence and hash UNKNOWN (Q-04b-G)
            _LOG.exception("mirror read of the topic failed; sequence and config hash unknown")
            self._read_error = f"the mirror read of the topic failed ({type(e).__name__})"
            self._read_refused = _NO_RETRY_STATUS.search(str(e)) is not None
            return
        self._read_error = None
        self._read_refused = False
        if self._seq is None and msgs:
            self._seq = len(msgs)
        if self._config_hash is None:
            for raw in reversed(msgs):
                try:
                    f = decode(raw).fields
                except (ValueError, UnknownRecordKind):
                    continue
                if f.get("k") == "config":
                    self._config_hash = cast(str, f["ph"])
                    break

    def latest_config_hash(self) -> str | None:
        if self._config_hash is None:
            self._load()
        return self._config_hash

    def last_sequence(self) -> int | None:
        if self._seq is None:
            self._load()
        return self._seq

    def read_error(self) -> str | None:
        """Q-04b-G: a failed topic read is UNKNOWN, not a first run. Asking again retries the read once, except
        after HTTP 403 or 429 (project no-retry rule): then the first error stands."""
        if (self._loaded and self._read_error is not None and not self._read_refused
                and self._seq is None and self._config_hash is None):
            self._loaded = False
            self._load()
        return self._read_error


def make_record_log(p: Policy, chain: Chain | None, topic_id: str | None, jsonl_path: str, uaid: str, *,
                    ens: str | None = None) -> RecordLog:
    """HcsLog in LIVE, JsonlLog in PAPER. `uaid` is the run's agent id, once per log (Q-01b-1)."""
    if p.mode == "LIVE":
        if chain is None or not topic_id:
            raise ValueError("LIVE record log needs a chain and a topic id")
        return HcsLog(topic_id, chain, uaid, p.hold_log_every, ens=ens)
    return JsonlLog(jsonl_path, uaid, p.hold_log_every, ens=ens)


def _record_logs_conform(h: HcsLog, j: JsonlLog) -> list[RecordLog]:  # mypy proves both satisfy RecordLog
    return [h, j]
