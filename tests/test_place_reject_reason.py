"""Ticket 35: the reason of a not-accepted place is kept in `order_ack` (300 chars at most) and a REJECTED place prints one
plain line through the guarded printer. No retry, strategy, record or decision changes."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_executor import quote, rig
from test_live_startup import _agent_on
from test_tick import ApproveAll, Proceed, QuoteStrategy
from venue_fakes import OWN_ACCOUNT, M

from mercatrix import review as review_mod
from mercatrix.termlog import TermPrinter
from mercatrix.venue import prism_wire as w
from mercatrix.venue.endpoints import PRISM_BASE_URL
from mercatrix.venue.fake import FakeOrderWire, FakePrism
from mercatrix.venue.prism_orders import PrismOrdersClient
from mercatrix.venue.prism_read import StubPrismRead

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
TOKEN = "Bearer eyJhbGciOiJIUzI1NiJ9.SECRETPAYLOAD1.SECRETSIG123456"
KEY = "ab12" * 16


def _acks(r: Any) -> list[dict[str, Any]]:
    return [e.data for e in r.ledger.store.events("order_ack")]


def _client(handler: Any) -> PrismOrdersClient:
    return PrismOrdersClient(httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(handler)),
                             FakeOrderWire(), None, OWN_ACCOUNT, "0x" + "1" * 40)


def _reply(msg: str, code: int = 3) -> Any:
    return lambda req: httpx.Response(200, content=w.grpc_body(b"", status=code, message=msg))


def test_a_rejected_reply_reason_lands_in_order_ack_and_in_a_line(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.ex.orders = _client(_reply("price too far from the book"))  # type: ignore[assignment]
    r.ex.apply(quote(330_000, None))
    (ack,) = _acks(r)
    assert ack["status"] == "REJECTED" and ack["reason"] == "http=200 grpc-status=3 grpc-message=price too far from the book"
    (line,) = r.ex.take_place_lines()
    assert line == (f"place REJECTED {str(M)[-8:]} BUY_YES 33c: "
                    "http=200 grpc-status=3 grpc-message=price too far from the book")
    assert r.ex.take_place_lines() == []  # drained once


def test_http_4xx_and_our_own_refusal_keep_their_text(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.ex.orders = _client(lambda req: httpx.Response(400))  # type: ignore[assignment]
    r.ex.apply(quote(330_000, None))
    assert _acks(r)[-1]["reason"] == "http=400"

    class Refuses(PrismOrdersClient):
        def place(self, *a: Any, **k: Any) -> Any:
            from mercatrix.venue.prism_orders import OrderNotSent

            raise OrderNotSent("place: no login yet; nothing built, signed or sent")

    (tmp_path / "b").mkdir()
    r2 = rig(tmp_path / "b")
    r2.ex.orders = Refuses(httpx.Client(base_url=PRISM_BASE_URL), FakeOrderWire(), None, OWN_ACCOUNT, "0x" + "1" * 40)  # type: ignore[assignment]
    r2.ex.apply(quote(330_000, None))
    assert _acks(r2)[-1]["reason"] == "place: no login yet; nothing built, signed or sent"
    assert "no login yet" in r2.ex.take_place_lines()[0]


def test_the_stored_reason_is_cut_to_300_chars(tmp_path: Path, no_network: None) -> None:
    from mercatrix.domain import IntentId, SubmitResult
    from mercatrix.ledger import ACK_REASON_MAX

    assert ACK_REASON_MAX == 300
    r = rig(tmp_path)
    r.ledger.before_send(IntentId("i-1"), M, "BUY_YES", 330_000, 3_000_000, 0.4, NOW)  # type: ignore[arg-type]
    r.ledger.on_submit(IntentId("i-1"), SubmitResult(IntentId("i-1"), None, "REJECTED", reason="x" * 900), NOW)
    assert len(_acks(r)[-1]["reason"]) == 300


def test_no_token_shaped_text_reaches_the_ack_or_the_line(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.ex.orders = _client(_reply(f"denied {TOKEN} key {KEY}"))  # type: ignore[assignment]
    r.ex.apply(quote(330_000, None))
    stored = _acks(r)[-1]["reason"]
    (line,) = r.ex.take_place_lines()
    for text in (stored, line):
        assert "[redacted]" in text and "SECRETPAYLOAD1" not in text and KEY not in text and "Bearer" not in text


def test_an_accepted_place_adds_no_reason_and_no_line(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.ex.apply(quote(400_000, 600_000))
    acks = _acks(r)
    assert acks and all(a["status"] == "ACCEPTED" and "reason" not in a for a in acks)
    assert r.ex.take_place_lines() == []


# --- through the agent's guarded printer ------------------------------------------------------------------


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: FakePrism):  # type: ignore[no-untyped-def]
    ag, _ = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    return ag


def test_the_agent_prints_the_line_once_and_an_accepted_tick_prints_none(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch,
                                                                         no_network: None) -> None:
    fake = FakePrism(upstream=StubPrismRead())
    ag = _agent(tmp_path, monkeypatch, fake)
    out = io.StringIO()
    ag.line_printer = TermPrinter(out, True, False)
    ag.tick(NOW)  # accepted
    assert "place REJECTED" not in out.getvalue()
    fake.fail_next[w.CREATE_INTENT] = [400]
    ag.tick(NOW)
    lines = [ln for ln in out.getvalue().splitlines() if ln.startswith("place REJECTED")]
    assert len(lines) == 1 and lines[0].endswith("http=400") and " BUY_YES " in lines[0]


def test_a_broken_stream_never_fails_the_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    fake = FakePrism(upstream=StubPrismRead())
    ag = _agent(tmp_path, monkeypatch, fake)

    class Broken(io.StringIO):
        def write(self, s: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

    ag.line_printer = TermPrinter(Broken(), True, False)
    fake.fail_next[w.CREATE_INTENT] = [400]
    ag.tick(NOW)  # does not raise
    assert ag.line_printer is None  # a closed stream stops the printing, as in ticket 27
    fake.fail_next[w.CREATE_INTENT] = [400]
    ag.tick(NOW)


def test_a_printer_without_note_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    fake = FakePrism(upstream=StubPrismRead())
    ag = _agent(tmp_path, monkeypatch, fake)
    ag.line_printer = lambda raw, seq: None
    fake.fail_next[w.CREATE_INTENT] = [400]
    ag.tick(NOW)
