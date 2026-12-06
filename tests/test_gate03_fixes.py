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
from mercatrix.store import SqliteStore, StoreEvent
from mercatrix.venue import prism_wire as w
from mercatrix.venue.book import BookTracker
from mercatrix.venue.chain import contract_call_body
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_read import MarketCache, PrismReadError, PrismReadHttp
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


@pytest.mark.parametrize("what", ["book", "portfolio"])
def test_trailers_only_error_is_read_failure(what: str, no_network: None) -> None:
    """gRPC-web PROTOCOL-WEB.md: a trailers-only reply carries grpc-status in the headers. Nonzero -> read failure."""
    read = _read(_trailers_only(fake_with_market(), {w.GET_BOOK, w.GET_PORTFOLIO}))
    if what == "book":
        with pytest.raises(PrismReadError):
            read.get_book(M)
    else:
        assert read.get_portfolio("0x" + "1" * 40).read_ok is False


@pytest.mark.parametrize("body", ["no_status", "cut_frame"])
def test_missing_grpc_status_is_read_failure(body: str, no_network: None) -> None:
    """A reply with no grpc-status anywhere, or a frame that does not parse, is a read failure (book and
    portfolio), never an empty read."""
    content = w.frame(b"") if body == "no_status" else w.grpc_body(b"")[:3]
    read = _read(lambda req: httpx.Response(200, content=content))
    with pytest.raises(PrismReadError):
        read.get_book(M)
    assert read.get_portfolio("0x" + "1" * 40).read_ok is False


def test_failed_portfolio_reads_never_clear_the_halt(tmp_path: Path, no_network: None) -> None:
    """R27: with NO own order resting, a portfolio read that always fails still returns a count > 0 (the HALT
    cannot be cleared or skipped by reads that tell us nothing)."""
    fake = fake_with_market()
    r = rig(tmp_path, fake)
    for handler in (_trailers_only(fake, {w.GET_PORTFOLIO}),
                    lambda req: httpx.Response(200, content=w.frame(b"")) if req.url.path == w.GET_PORTFOLIO
                    else fake(req)):
        tr = httpx.MockTransport(handler)
        r.read.inner._http._transport = tr  # type: ignore[attr-defined]
        assert fake.resting(M) == []
        assert cancel_all_and_wait(r.read, r.ex, "0x" + "1" * 40, 2, 60.0) > 0


def test_startup_halts_when_portfolio_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 no_network: None) -> None:
    from test_live_startup import _agent_on
    from test_tick import _records

    from mercatrix.venue.prism_read import StubPrismRead

    fake = FakePrism(upstream=StubPrismRead())
    ag, _ = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.read.inner._http._transport = httpx.MockTransport(_trailers_only(fake, {w.GET_PORTFOLIO}))  # type: ignore[attr-defined]
    ag.startup()
    assert [x.get("cz") for x in _records(tmp_path) if x["k"] == "state"] == ["resting_after_cancel_all"]


# --- M1 (controller ruling: no crash; cancel, record, HALT if the cancel fails) -------------------


def _boom_on_second(r: object, where: str) -> None:
    calls = {"n": 0}

    def wrap(real: Callable[..., object]) -> Callable[..., object]:
        def f(*a: object, **k: object) -> object:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError(f"{where} failed")
            return real(*a, **k)

        return f

    if where == "stop_requested":
        r.ex.stop_requested = wrap(lambda: False)  # type: ignore[attr-defined]
    elif where == "new_intent_id":
        r.orders.new_intent_id = wrap(r.orders.new_intent_id)  # type: ignore[attr-defined]
    elif where == "get_book":
        r.read.get_book = wrap(r.read.get_book)  # type: ignore[attr-defined]
    elif where == "before_send":
        r.ledger.before_send = wrap(r.ledger.before_send)  # type: ignore[attr-defined]
    else:
        r.ledger.on_submit = wrap(r.ledger.on_submit)  # type: ignore[attr-defined]


@pytest.mark.parametrize("where", ["stop_requested", "new_intent_id", "get_book", "before_send", "on_submit"])
def test_second_leg_error_cancels_first_leg(tmp_path: Path, where: str, no_network: None) -> None:
    """R13: an error anywhere in the second leg cancels the placed first leg; apply() returns (no crash) and the
    record is a Hold with the code; no HALT when the cancel is accepted."""
    r = rig(tmp_path)
    _boom_on_second(r, where)
    d = quote(400_000, 600_000)
    r.ex.apply(d)  # does not raise
    sent = r.ex.as_sent(d)
    assert (sent.kind.value, sent.code) == ("hold", "book_read_failed" if where == "get_book" else "leg_error")
    first = r.fake.places[0].tx_id
    assert r.fake.state(first) == "CANCELED"
    if where == "on_submit":  # the second leg reached the venue before the ledger step failed: cancel it too
        second = r.fake.places[1].tx_id
        assert r.fake.cancels == [first, second] and r.fake.state(second) == "CANCELED"
    else:
        assert r.fake.cancels == [first] and len(r.fake.places) == 1
    assert r.ex.take_halts() == []


@pytest.mark.parametrize("cancel_fault", ["unknown_503", "raises"])
def test_second_leg_error_cancel_fails_halts(tmp_path: Path, cancel_fault: str, no_network: None) -> None:
    """Q-03-7: an UNKNOWN cancel result or an exception from the cancel -> HALT reconcile_mismatch, one try only.
    (A REJECTED cancel back to OPEN: test_second_leg_fail_rejected_cancel_back_to_open; since ticket 30 a 4xx there HALTs too.)"""
    r = rig(tmp_path)
    _boom_on_second(r, "new_intent_id")
    if cancel_fault == "unknown_503":
        r.fake.fail_next[w.CANCEL_INTENT] = [503]
    else:
        def boom(*a: object, **k: object) -> object:
            raise RuntimeError("cancel blew up")

        r.orders.cancel = boom  # type: ignore[method-assign]
    r.ex.apply(quote(400_000, 600_000))
    assert r.fake.requests.count(w.CANCEL_INTENT) == (1 if cancel_fault == "unknown_503" else 0)  # no retry
    (h,) = r.ex.take_halts()
    assert h[0] == "reconcile_mismatch" and r.fake.places[0].tx_id in h[1]
    assert r.ex.take_halts() == []  # drained once


@pytest.mark.parametrize("path", ["leg_error", "leg_rejected"])
def test_second_leg_fail_rejected_cancel_back_to_open(tmp_path: Path, path: str, no_network: None) -> None:
    """Q-03-7, R15 (FIX OrderCancelReject leaves the order in its prior state): a REJECTED cancel of the first leg
    returns it to OPEN, on both the leg-error path and the normal fail path, and reconcile handles a fill. Since
    ticket 30 (ticket 28 rule B) an HTTP 4xx on the cancel is also never re-sent and queues one HALT
    reconcile_mismatch: the order is OPEN again but no second cancel is sent."""
    from mercatrix.domain import OrderState

    r = rig(tmp_path)
    if path == "leg_error":
        _boom_on_second(r, "new_intent_id")
    else:
        r.fake.fail_next[w.CREATE_INTENT] = [0, 400]  # leg 2 REJECTED
    r.fake.fail_next[w.CANCEL_INTENT] = [400]  # the cancel of leg 1 is REJECTED
    r.ex.apply(quote(400_000, 600_000))
    first = IntentId(r.fake.places[0].tx_id)
    assert r.fake.requests.count(w.CANCEL_INTENT) == 1
    (halt,) = r.ex.take_halts()  # ticket 30 (28 rule B): an HTTP 4xx on step 2 is never re-sent and HALTs
    assert halt[0] == "reconcile_mismatch" and "refused" in halt[1]
    assert r.ledger.order(first).state == OrderState.OPEN
    assert r.fake.state(first) == "OPEN"


@pytest.mark.parametrize("cancel_fails", [False, True])
def test_second_leg_error_cancels_first_leg_through_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         cancel_fails: bool, no_network: None) -> None:
    """Controller M1 ruling at tick level: the second leg raises -> the first leg is cancelled, the Hold
    `leg_error` record is written, no exception leaves Agent.tick; HALT reconcile_mismatch only when that cancel
    fails (one try, no retry)."""
    from test_live_startup import _agent_on
    from test_tick import ApproveAll, Proceed, QuoteStrategy, _records

    from mercatrix import review as review_mod
    from mercatrix.venue.prism_read import StubPrismRead

    fake = FakePrism(upstream=StubPrismRead())
    ag, orders = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    halts: list[str] = []
    real_halt = ag.risk.halt
    monkeypatch.setattr(ag.risk, "halt", lambda c, dt: halts.append(c) or real_halt(c, dt))
    calls = {"n": 0}
    real = orders.new_intent_id

    def second_fails(now: object) -> IntentId:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("id source failed")
        return real(now)  # type: ignore[arg-type]

    orders.new_intent_id = second_fails  # type: ignore[method-assign]
    if cancel_fails:
        fake.fail_next[w.CANCEL_INTENT] = [503]
    ag.tick(NOW)  # no exception leaves the tick
    first = fake.places[0].tx_id
    assert len(fake.places) == 1 and fake.requests.count(w.CANCEL_INTENT) == 1  # one cancel try, no retry
    assert fake.state(first) == ("OPEN" if cancel_fails else "CANCELED")
    recs = _records(tmp_path)
    assert ("hold", "leg_error") in [(x["k"], x.get("code")) for x in recs]
    assert halts == (["reconcile_mismatch"] if cancel_fails else [])
    assert [x.get("cz") for x in recs if x["k"] == "state"] == (["reconcile_mismatch"] if cancel_fails else [])


def test_second_leg_error_halts_through_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            no_network: None) -> None:
    """Agent.tick does not crash; it records the Hold and one `state` record HALTED reconcile_mismatch."""
    from test_live_startup import _agent_on
    from test_tick import ApproveAll, Proceed, QuoteStrategy, _records

    from mercatrix import review as review_mod
    from mercatrix.venue.prism_read import StubPrismRead

    fake = FakePrism(upstream=StubPrismRead())
    ag, orders = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    calls = {"n": 0}
    real = orders.new_intent_id

    def second_fails(now: object) -> IntentId:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("id source failed")
        return real(now)  # type: ignore[arg-type]

    orders.new_intent_id = second_fails  # type: ignore[method-assign]
    fake.fail_next[w.CANCEL_INTENT] = [503]
    ag.tick(NOW)  # no crash
    kinds = [(x["k"], x.get("code"), x.get("cz")) for x in _records(tmp_path)]
    assert ("state", None, "reconcile_mismatch") in kinds and ("hold", "leg_error", None) in kinds


# --- M2 -------------------------------------------------------------------------------------


def test_make_executor_stop_check_from_store(tmp_path: Path, no_network: None) -> None:
    """R40 (4a replaces the fail-closed always-True check): a fresh Store with no stop_request lets a send through;
    a stop_request in the Store blocks every later place."""
    fake = fake_with_market()
    read, orders = clients(fake)
    p = Policy(mode="PAPER")
    ledger = OrderLedger(p, SqliteStore(str(tmp_path / "s.db")))
    ex = make_executor(p, orders, MarketCache(read, p.metadata_refresh), ledger, ledger.store)
    assert ex.stop_requested() is False
    d = quote(400_000, 600_000)
    assert [r.status for r in ex.apply(d)] == ["ACCEPTED", "ACCEPTED"]
    ledger.store.append(StoreEvent("stop_request", NOW, {"request_id": "s-1", "source": "cli"}))
    assert ex.stop_requested() is True
    d2 = quote(300_000, 700_000)
    assert ex.apply(d2) == []
    assert len(fake.places) == 2
    assert ex.as_sent(d2).code == "stop_requested"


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


# --- reviewer signer probes (lows, under 10 min) ---------------------------------------------

OWN = "0.0.10976519"


def _bound_signer() -> object:
    """A throwaway signer bound to our account (as make_venue binds it)."""
    from mercatrix.domain import Usd
    from mercatrix.venue.signer import AllowlistSigner

    base = throwaway_signer()
    return AllowlistSigner(base._secrets, base.allow, Usd(4.0), account_id=OWN)  # type: ignore[call-arg]


def _with_payer(body: bytes, account: str) -> bytes:
    from hiero_sdk_python.hapi.services import basic_types_pb2 as bt
    from hiero_sdk_python.hapi.services import transaction_pb2

    b = transaction_pb2.TransactionBody.FromString(body)
    s, r, n = (int(x) for x in account.split("."))
    b.transactionID.accountID.CopyFrom(bt.AccountID(shardNum=s, realmNum=r, accountNum=n))
    return b.SerializeToString()


def test_signer_checks_payer() -> None:
    call = contract_call_body(PRISM, bytes.fromhex("40526e47") + bytes(32))
    s = _bound_signer()
    assert s.sign(SignRequest("contract_call_prism", PRISM, _with_payer(call, OWN), None))  # type: ignore[attr-defined]
    with pytest.raises(SignRefused, match="payer"):
        s.sign(SignRequest("contract_call_prism", PRISM, _with_payer(call, "0.0.666"), None))  # type: ignore[attr-defined]


def test_signer_checks_selector() -> None:
    """Only cancelAuthorization(uint128) may be called on the Prism contract (Take settlement is below the cut)."""
    with pytest.raises(SignRefused, match="function"):
        throwaway_signer().sign(SignRequest("contract_call_prism", PRISM,
                                            contract_call_body(PRISM, bytes.fromhex("a9059cbb") + bytes(64),
                                                                               payer="0.0.1001"), None))


def test_signer_checks_approve_owner() -> None:
    from mercatrix.domain import Usd
    from mercatrix.venue.chain import approve_body

    usdc = ALLOW["token_approve_usdc"]
    s = _bound_signer()
    ok = _with_payer(approve_body(usdc, OWN, PRISM, 4_000_000), OWN)
    assert s.sign(SignRequest("token_approve_usdc", usdc, ok, Usd(4.0)))  # type: ignore[attr-defined]
    bad = _with_payer(approve_body(usdc, "0.0.666", PRISM, 4_000_000), OWN)
    with pytest.raises(SignRefused, match="owner"):
        s.sign(SignRequest("token_approve_usdc", usdc, bad, Usd(4.0)))  # type: ignore[attr-defined]
