"""R102: the PAPER record log. One JSONL line per record, same bytes as the HCS encoder, local seq."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import PAPER_POLICY

from mercatrix.domain import Decision, DecisionKind, MarketId, MatchClass, Prob
from mercatrix.hcslog import JsonlLog, make_record_log, read_paper_log
from mercatrix.policy import load_policy
from mercatrix.records import RecordTooLarge, UnknownRecordKind, encode

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
UAID = "uaid:aid:test;nativeId=hedera:testnet:0.0.1"
HASH = "cd" * 32


def _hold(code: str) -> bytes:
    d = Decision(MarketId("m1"), DecisionKind.HOLD, code, "why", None, MatchClass.ADJUSTABLE, Prob(0.41), Prob(0.03),
                 None, None, None)
    return encode(d, HASH, UAID, {"t": T0, "ri": "2cf85d99"})


def test_paper_log_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "r.jsonl"
    log = JsonlLog(str(path), "uaid:paper:test")
    recs = [_hold("a"), _hold("bb"), _hold("ccc")]
    receipts = [log.submit(r, timeout_s=1.0) for r in recs]
    assert [r.status for r in receipts] == ["SUCCESS"] * 3
    assert [r.sequence for r in receipts] == [1, 2, 3]
    assert log.last_sequence() == 3
    lines = path.read_bytes().splitlines()
    assert len(lines) == 3
    for seq, (line, rec) in enumerate(zip(lines, recs, strict=True), start=1):
        # the record bytes sit in the line verbatim: same bytes as the HCS message
        assert line == b'{"seq":%d,"rec":' % seq + rec + b"}"
        assert json.loads(line)["seq"] == seq
    assert read_paper_log(str(path)) == list(enumerate(recs, start=1))


def test_paper_log_seq_continues_after_restart(tmp_path: Path) -> None:
    path = str(tmp_path / "r.jsonl")
    JsonlLog(path, "uaid:paper:test").submit(_hold("a"), 1.0)
    JsonlLog(path, "uaid:paper:test").submit(_hold("b"), 1.0)
    again = JsonlLog(path, "uaid:paper:test")
    assert again.last_sequence() == 2
    assert again.submit(_hold("c"), 1.0).sequence == 3


def test_paper_log_empty(tmp_path: Path) -> None:
    log = JsonlLog(str(tmp_path / "none.jsonl"), "uaid:paper:test")
    assert log.last_sequence() is None
    assert log.latest_config_hash() is None
    assert read_paper_log(str(tmp_path / "none.jsonl")) == []


def test_paper_log_same_checks_as_hcs(tmp_path: Path) -> None:
    path = tmp_path / "r.jsonl"
    log = JsonlLog(str(path), "uaid:paper:test")
    with pytest.raises(RecordTooLarge):
        log.submit(b'{"k":"hold","pad":"' + b"x" * 1100 + b'"}', 1.0)
    with pytest.raises(UnknownRecordKind):
        log.submit(b'{"k":"status"}', 1.0)
    assert not path.exists() or path.read_bytes() == b""
    assert log.last_sequence() is None


def test_make_record_log_paper_is_jsonl(tmp_path: Path) -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    assert isinstance(make_record_log(p, None, None, str(tmp_path / "r.jsonl"), "uaid:paper:test"), JsonlLog)


def test_paper_log_torn_final_line(tmp_path: Path) -> None:
    """A crash mid-write leaves a final line with no newline: readers ignore it; a restart cuts it off and
    goes on, so the next line is never glued to the torn bytes (gate-01b L1)."""
    path = tmp_path / "r.jsonl"
    JsonlLog(str(path), "uaid:paper:test").submit(_hold("a"), 1.0)
    good = path.read_bytes()
    path.write_bytes(good + b'{"seq":2,"rec":{"k":"ho')
    assert [s for s, _ in read_paper_log(str(path))] == [1]
    log = JsonlLog(str(path), "uaid:paper:test")
    assert log.last_sequence() == 1
    assert path.read_bytes() == good
    assert log.submit(_hold("b"), 1.0).sequence == 2
    assert [s for s, _ in read_paper_log(str(path))] == [1, 2]


def test_paper_log_bad_middle_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "r.jsonl"
    JsonlLog(str(path), "uaid:paper:test").submit(_hold("a"), 1.0)
    path.write_bytes(b'{"seq":1,"rec":{"k":"ho\n' + path.read_bytes())
    with pytest.raises(ValueError):
        read_paper_log(str(path))
    with pytest.raises(ValueError):
        JsonlLog(str(path), "uaid:paper:test")
