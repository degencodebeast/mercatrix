"""Gate 03 fix round 1 (Opus half): H1 trailers-only gRPC-web errors, M1 second-leg exceptions, M2 the stop pin
until 4a, L1 signer unknown fields, L2 invalid UTF-8, L3 late first read, L4 canary UNKNOWN place."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY
from test_executor import quote, rig
from test_live_startup import _rt
from venue_fakes import ALLOW, NOW, M, clients, fake_with_market, order, throwaway_signer

from mercatrix import ops
from mercatrix.domain import Book, BookOrder, IntentId, MarketId, Micros, Shares
from mercatrix.executor import cancel_all_and_wait, make_executor
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy, load_policy
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore
from mercatrix.venue import prism_wire as w
from mercatrix.venue.book import BookTracker
from mercatrix.venue.chain import contract_call_body
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_read import MarketCache, PrismReadHttp
from mercatrix.venue.signer import SignRefused, SignRequest

PRISM = ALLOW["contract_call_prism"]
RESTING_ASK = "0198f000-0000-7000-8000-000000000001"


def _trailers_only(fake: FakePrism, paths: set[str], status: str = "14") -> Callable[[httpx.Request], httpx.Response]:
    """HTTP 200, grpc-status in the HEADERS, empty body: a gRPC-web trailers-only error reply."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path in paths:
            return httpx.Response(200, headers={"content-type": "application/grpc-web+proto", "grpc-status": status,
                                                "grpc-message": "unavailable"}, content=b"")
        return fake(req)

    return handler


def _read(handler: Callable[[httpx.Request], httpx.Response]) -> PrismReadHttp:
    return PrismReadHttp(httpx.Client(base_url="https://prism.market", transport=httpx.MockTransport(handler)),
                         clock=lambda: NOW)


# --- H1 -------------------------------------------------------------------------------------


def test_getbook_trailers_only_error_is_not_an_empty_book(no_network: None) -> None:
    fake = fake_with_market()
    fake.seed(M, [order(RESTING_ASK, "BUY_NO", 480_000)])
    with pytest.raises(Exception, match="grpc-status 14"):
        _read(_trailers_only(fake, {w.GET_BOOK})).get_book(M)


def test_reply_without_any_status_is_an_error() -> None:
    """No grpc-status in headers or trailers: never read as OK."""
    with pytest.raises(w.WireError, match="no grpc-status"):
        w.reply_payload(w.frame(b""), {})
    assert w.reply_payload(w.frame(b"x"), {"grpc-status": "0"}) == b"x"  # header status counts
    assert w.reply_payload(w.grpc_body(b"y")) == b"y"  # trailer status counts
    with pytest.raises(w.WireError, match="grpc-status 5"):
        w.reply_payload(w.grpc_body(b"y"), {"grpc-status": "5"})


def test_portfolio_trailers_only_error_is_not_read_ok(no_network: None) -> None:
    p = _read(_trailers_only(fake_with_market(), {w.GET_PORTFOLIO})).get_portfolio("0x" + "1" * 40)
    assert not p.read_ok


def test_markets_trailers_only_error_raises(no_network: None) -> None:
    with pytest.raises(Exception, match="grpc-status 14"):
        _read(_trailers_only(fake_with_market(), {w.GET_MARKETS})).get_markets()


def test_executor_never_crosses_on_trailers_only_book(tmp_path: Path, no_network: None) -> None:
    """Our bid at 52c must not go out against the resting 52c ask when GetBook is a trailers-only error."""
    fake = fake_with_market()
    fake.seed(M, [order(RESTING_ASK, "BUY_NO", 480_000)])
    r = rig(tmp_path, fake)
    tr = httpx.MockTransport(_trailers_only(fake, {w.GET_BOOK}))
    r.orders._http._transport = tr  # type: ignore[attr-defined]
    r.read.inner._http._transport = tr  # type: ignore[attr-defined]
    d = quote(520_000, None)
    r.ex.apply(d)
    assert fake.places == [] and r.ex.as_sent(d).code == "book_read_failed"


def test_startup_cancel_all_on_trailers_only_portfolio(tmp_path: Path, no_network: None) -> None:
    """R27: an own order rests and every portfolio read is a trailers-only error -> the count left is > 0, so
    the agent halts `resting_after_cancel_all`."""
    fake = fake_with_market()
    r = rig(tmp_path, fake)
    r.ex.apply(quote(400_000, None))
    assert len(fake.resting(M)) == 1
    tr = httpx.MockTransport(_trailers_only(fake, {w.GET_PORTFOLIO}))
    r.orders._http._transport = tr  # type: ignore[attr-defined]
    r.read.inner._http._transport = tr  # type: ignore[attr-defined]
    assert cancel_all_and_wait(r.read, r.ex, "0x" + "1" * 40, 2, 60.0) > 0


# --- M1 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["stop_requested", "new_intent_id", "get_book", "before_send", "on_submit"])
def test_second_leg_exception_cancels_first_leg(tmp_path: Path, where: str, no_network: None) -> None:
    """R13: an exception anywhere in the second leg still cancels the placed first leg, then propagates."""
    r = rig(tmp_path)
    calls = {"n": 0}

    def boom_on_second(real: Callable[..., object]) -> Callable[..., object]:
        def f(*a: object, **k: object) -> object:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError(f"{where} failed")
            return real(*a, **k)

        return f

    if where == "stop_requested":
        r.ex.stop_requested = boom_on_second(lambda: False)  # type: ignore[assignment]
    elif where == "new_intent_id":
        r.orders.new_intent_id = boom_on_second(r.orders.new_intent_id)  # type: ignore[method-assign]
    elif where == "get_book":
        r.read.get_book = boom_on_second(r.read.get_book)  # type: ignore[method-assign]
    elif where == "before_send":
        r.ledger.before_send = boom_on_second(r.ledger.before_send)  # type: ignore[method-assign]
    else:
        r.ledger.on_submit = boom_on_second(r.ledger.on_submit)  # type: ignore[method-assign]
    d = quote(400_000, 600_000)
    if where == "get_book":  # a failed book read is a handled leg failure: Hold `book_read_failed`, no raise
        r.ex.apply(d)
        assert r.ex.as_sent(d).code == "book_read_failed"
    else:
        with pytest.raises(RuntimeError, match="failed"):
            r.ex.apply(d)
    first = r.fake.places[0].tx_id
    assert r.fake.state(first) == "CANCELED"
    if where == "on_submit":  # the second leg reached the venue before the ledger step failed: cancel it too
        second = r.fake.places[1].tx_id
        assert r.fake.cancels == [first, second] and r.fake.state(second) == "CANCELED"
    else:
        assert r.fake.cancels == [first] and len(r.fake.places) == 1


# --- M2 -------------------------------------------------------------------------------------


def test_real_build_sends_no_place_until_4a(tmp_path: Path, no_network: None) -> None:
    """R40 guard: make_executor's stop check blocks every place until ticket 4a builds it from the Store."""
    fake = fake_with_market()
    read, orders = clients(fake)
    p = Policy(mode="PAPER")
    ledger = OrderLedger(p, SqliteStore(str(tmp_path / "s.db")))
    ex = make_executor(p, orders, MarketCache(read, p.metadata_refresh), ledger, ledger.store)
    assert ex.stop_requested() is True
    d = quote(400_000, 600_000)
    assert ex.apply(d) == []
    assert fake.places == [] and w.CREATE_INTENT not in fake.requests
    assert ex.as_sent(d).code == "stop_requested"


# --- L1 -------------------------------------------------------------------------------------


def test_signer_refuses_body_with_unknown_fields() -> None:
    """A field the SDK proto does not know could carry a transaction the node reads differently: refuse."""
    body = contract_call_body(PRISM, b"\x40\x52\x6e\x47" + bytes(32))
    with pytest.raises(SignRefused, match="unknown fields"):
        throwaway_signer().sign(SignRequest("contract_call_prism", PRISM, body + w.enc_bytes(82, b"\x0a\x00"), None))


def test_signer_refuses_non_canonical_body() -> None:
    """Bytes that parse but re-encode differently (a repeated scalar field: last one wins) are refused."""
    body = contract_call_body(PRISM, b"\x40\x52\x6e\x47" + bytes(32))
    from hiero_sdk_python.hapi.services import transaction_pb2

    dup = body + transaction_pb2.TransactionBody(transactionFee=1).SerializeToString() * 2
    with pytest.raises(SignRefused):
        throwaway_signer().sign(SignRequest("contract_call_prism", PRISM, dup, None))


# --- L2 -------------------------------------------------------------------------------------


def test_invalid_utf8_is_wire_error() -> None:
    bad = w.enc_bytes(1, b"\xff\xfe")  # field 1 (tx_id / market) with invalid UTF-8
    with pytest.raises(w.WireError):
        w.decode_book(M, w.grpc_body(w.enc_bytes(1, bad)), NOW)
    with pytest.raises(w.WireError):
        w.decode_std(bad)


def test_get_portfolio_never_raises_on_bad_bytes(no_network: None) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=w.grpc_body(w.enc_bytes(2, w.enc_bytes(1, b"\xff\xfe"))))

    assert _read(handler).get_portfolio("0x" + "1" * 40).read_ok is False


@pytest.mark.parametrize("fn", ["book", "portfolio", "markets", "std"])
def test_decoders_raise_only_wire_error(fn: str) -> None:
    rnd = random.Random(3)
    bad: list[str] = []
    for _ in range(4000):
        payload = bytes(rnd.getrandbits(8) for _ in range(rnd.randint(0, 40)))
        body = w.grpc_body(payload)
        try:
            if fn == "book":
                w.decode_book(M, body, NOW)
            elif fn == "portfolio":
                w.decode_portfolio(body)
            elif fn == "markets":
                w.decode_markets(body, Micros(10_000))
            else:
                w.decode_std(payload)
        except w.WireError:
            pass
        except Exception as e:  # noqa: BLE001
            bad.append(type(e).__name__)
    assert not bad, sorted(set(bad))


# --- L3 -------------------------------------------------------------------------------------


def test_late_first_read_market_first_seen_is_not_start() -> None:
    """R108: only orders in a book read at start count as seen before start; a market first read 2 h later
    gets first-seen = that read time."""
    t = BookTracker(start=NOW)
    o = BookOrder(IntentId("not-a-uuid"), "0.0.5", "BUY_YES", Micros(500_000), Shares(1), Shares(0), Shares(1), None)
    early = BookOrder(IntentId("early"), "0.0.5", "BUY_YES", Micros(400_000), Shares(1), Shares(0), Shares(1), None)
    t.observe(Book(M, (early,), NOW + timedelta(seconds=3)))  # first tick, just after start
    late = NOW + timedelta(hours=2)
    t.observe(Book(MarketId("other"), (o,), late))
    assert t.first_seen(early.intent) == NOW
    assert t.first_seen(o.intent) == late


# --- L4 -------------------------------------------------------------------------------------


def test_canary_unknown_place_still_cancels(tmp_path: Path, no_network: None) -> None:
    """R115: an UNKNOWN place may rest, so the canary still sends the cancel by id and reports it."""
    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    fake.seed(M, [order("seed-bid", "BUY_YES", 520_000), order("seed-ask", "BUY_NO", 60_000)])
    fake.fail_next[w.CREATE_INTENT] = [503]
    read, orders = clients(fake, throwaway_signer())
    lines: list[str] = []
    intent, r = ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders,
                               out=lines.append, now=NOW)
    assert fake.cancels == [intent] and r.status == "UNKNOWN"
    assert lines[:2] == [f"place UNKNOWN intent {intent}", f"cancel REJECTED intent {intent}"]
