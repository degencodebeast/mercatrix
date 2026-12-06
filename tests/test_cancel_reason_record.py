"""Ticket 28 item 3: the cancel reason is scrubbed, then written into the EXISTING `why` field of the cancel
record, inside the existing 1024 B budget. No new field, no schema change."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import httpx
import pytest
from test_executor import quote, rig
from test_records import EXTRAS, HASH, UAID, _worst_decision
from venue_fakes import M

from mercatrix.domain import Decision, DecisionKind
from mercatrix.records import MAX_RECORD_BYTES, WHY_MAX_BYTES, encode
from mercatrix.venue import prism_wire as w
from mercatrix.venue.prism_orders import classify_with_reason

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIweDEyMzQ1Njc4OSJ9.c2lnbmF0dXJlLWJ5dGVz"
HEX64 = "ab12" * 16
B64 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU2Nzg5"


def _reason(msg: str) -> str:
    r = classify_with_reason(httpx.Response(200, content=w.grpc_body(b"", status=2, message=msg)))[2]
    assert r is not None
    return r


@pytest.mark.parametrize("secret", [JWT, HEX64, B64, "Bearer abc123", "bearer   Zm9v", "0x" + HEX64])
def test_token_shaped_text_is_redacted(secret: str) -> None:
    r = _reason(f"denied for {secret} sorry")
    assert "[redacted]" in r and "denied for" in r and "sorry" in r
    for piece in (JWT.split(".")[1], HEX64, B64, "abc123", "Zm9v"):
        assert piece not in r


def test_short_plain_text_is_kept() -> None:
    assert "mirror lag, try later (code 7)" in _reason("mirror lag, try later (code 7)")


def test_percent_encoded_token_is_redacted_too() -> None:
    assert JWT.split(".")[1] not in _reason(JWT.replace(".", "%2E"))


def test_grpc_message_in_a_response_header() -> None:
    resp = httpx.Response(200, content=b"", headers={"grpc-status": "2", "grpc-message": "from%20header"})
    st, _, reason = classify_with_reason(resp)
    assert st == "UNKNOWN" and reason is not None and "grpc-message=from header" in reason


def test_header_message_is_scrubbed_too() -> None:
    resp = httpx.Response(200, content=b"", headers={"grpc-status": "13", "grpc-message": f"Bearer {HEX64}"})
    reason = classify_with_reason(resp)[2]
    assert reason is not None and HEX64 not in reason and "[redacted]" in reason


@pytest.mark.parametrize("status", ["x" * 500, "2" * 400, "-1", "", "0x2", HEX64])
def test_garbage_or_long_grpc_status(status: str) -> None:
    resp = httpx.Response(200, content=b"", headers={"grpc-status": status})
    st, _, reason = classify_with_reason(resp)
    assert reason is not None and len(reason) < 120
    assert "grpc-status=invalid" in reason or status in ("-1", "", "0x2") or "grpc-status=" in reason
    assert not any(ch * 12 in reason for ch in "x2") and HEX64 not in reason
    assert st in ("UNKNOWN", "REJECTED") and classify_with_reason(resp)[0] == st


def test_long_message_is_cut() -> None:
    assert len(_reason("word " * 300)) <= 260


# --- the record --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [DecisionKind.REPRICE, DecisionKind.PULL, DecisionKind.REFUSE, DecisionKind.HOLD])
def test_worst_case_record_with_a_cancel_note_still_fits(kind: DecisionKind) -> None:
    base = _worst_decision(kind)
    noted = dataclasses.replace(base, reason=f"cancel UNKNOWN: {'r' * 60}; {base.reason}")
    before = encode(base, HASH, UAID, dict(EXTRAS[kind]))
    after = encode(noted, HASH, UAID, dict(EXTRAS[kind]))
    assert len(after) < MAX_RECORD_BYTES and len(after) <= len(before)
    rec = json.loads(after)
    assert rec["why"].startswith("cancel UNKNOWN: ") and set(rec) == set(json.loads(before))  # same fields
    assert len(rec["why"].encode()) <= WHY_MAX_BYTES


def test_pull_with_unconfirmed_cancel_records_the_reason(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.ex.apply(quote(400_000, None))
    r.fake.cancel_error = (2, "mirror lag")
    pull = Decision(M, DecisionKind.PULL, "stale", "stale ref", None, None, None, None, None, None, None)
    r.ex.apply(pull)
    sent = r.ex.as_sent(pull)
    assert sent is not pull and sent.code == pull.code and sent.kind == DecisionKind.PULL
    assert sent.reason.startswith("cancel UNKNOWN: http=200 grpc-status=2") and sent.reason.endswith("; stale ref")
    assert "mirror lag" in sent.reason


def test_confirmed_cancel_leaves_the_decision_unchanged(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.ex.apply(quote(400_000, None))
    pull = Decision(M, DecisionKind.PULL, "stale", "stale ref", None, None, None, None, None, None, None)
    r.ex.apply(pull)
    assert r.ex.as_sent(pull) is pull
