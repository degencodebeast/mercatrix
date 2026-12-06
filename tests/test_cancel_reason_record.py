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


# --- gate fix 6D: the note goes after the names ------------------------------------------------

NAMES4 = ["bid 40c", "ask 72c", "bid 41c", "ask 73c"]


def _cancel_phase(names: list[str], reason: str = "stale reference " + "r" * 80, hedge: str | None = "hedge 12c") -> Decision:
    from mercatrix.strategy import _cancel_why

    return Decision(M, DecisionKind.REPRICE, "reprice_cancel", _cancel_why(names, reason, hedge), None, None,
                    None, None, None, None, None, reprice_phase="cancel")


def _apply_with_note(tmp_path: Path, d: Decision) -> Decision:
    r = rig(tmp_path)
    r.ex.apply(quote(400_000, 600_000))
    r.ex.apply(quote(410_000, 590_000))
    assert len(r.ledger.cancel_all_ids(M)) == 4
    r.fake.cancel_error = (2, "mirror lag")
    r.ex.apply(d)
    return r.ex.as_sent(d)


def test_note_goes_after_every_name_and_the_record_fits(tmp_path: Path, no_network: None) -> None:
    d = _cancel_phase(NAMES4)
    sent = _apply_with_note(tmp_path, d)
    assert sent is not d
    raw = encode(sent, HASH, UAID, dict(EXTRAS[DecisionKind.PULL]))
    why = json.loads(raw)["why"]
    assert why.startswith("cancelled bid 40c, ask 72c, bid 41c, ask 73c; cancel UNKNOWN: ")  # all names, then note
    assert len(raw) < MAX_RECORD_BYTES and len(why.encode()) <= WHY_MAX_BYTES


def test_no_room_for_a_note_leaves_the_names_alone(tmp_path: Path, no_network: None) -> None:
    names = [f"{'bid' if i % 2 == 0 else 'ask'} {50 + i}c" for i in range(12)]
    d = _cancel_phase(names)
    sent = _apply_with_note(tmp_path, d)
    why = json.loads(encode(sent, HASH, UAID, dict(EXTRAS[DecisionKind.PULL])))["why"]
    assert all(n in why for n in names) or "+" in why  # names are never cut by the note
    assert "cancel UNKNOWN" not in why or all(n in why for n in names)


def test_note_with_a_scheduled_event_uses_the_smaller_why(tmp_path: Path, no_network: None) -> None:
    d = dataclasses.replace(_cancel_phase(NAMES4), event="FOMC rate decision")
    sent = _apply_with_note(tmp_path, d)
    why = json.loads(encode(sent, HASH, UAID, dict(EXTRAS[DecisionKind.PULL])))["why"]
    assert all(n in why for n in NAMES4)
