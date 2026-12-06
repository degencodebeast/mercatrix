"""R25 FakePrism contract, R26 market cache, R115/R123 login and JWT in memory, and the LIVE refusal of the real
order wire until ticket 03w (no request can be signed or sent)."""

from __future__ import annotations

import base64
from datetime import timedelta

import httpx
import pytest
from venue_fakes import MARKET, NOW, OWN_ACCOUNT, M, clients, fake_with_market, order, real_clients, throwaway_signer

from mercatrix.domain import IntentId, MarketId, Micros, PrismMarket, Shares, TxId, TxResult
from mercatrix.venue import prism_wire as w
from mercatrix.venue.endpoints import PRISM_BASE_URL
from mercatrix.venue.fake import FakeOrderWire
from mercatrix.venue.prism_orders import OrderNotSent, PendingOrderWire, PrismOrdersClient, WireFactsMissing, classify
from mercatrix.venue.prism_read import MarketCache, PrismReadError
from mercatrix.venue.signer import AllowlistSigner, SignRequest


def test_fake_prism_contract(no_network: None) -> None:
    """R25: place with intent X -> GetBook shows tx_id X; unknown cancel -> None; cancel of a non-live order ->
    its current state; slow cancels and dropped reads can be injected."""
    fake = fake_with_market(cancel_delay_reads=1)
    read, orders = clients(fake)
    x = orders.new_intent_id(NOW)
    assert w.uuid7_time(x, NOW + timedelta(seconds=1)) is not None  # client-made UUIDv7
    r = orders.place(x, M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    assert r.status == "ACCEPTED" and r.intent == x
    book = read.get_book(M)
    mine = [o for o in book.orders if o.intent == x]
    assert len(mine) == 1 and (mine[0].owner, mine[0].price, mine[0].remaining) == (OWN_ACCOUNT, 400_000, 2_500_000)
    assert fake.places[0].tx_id == x and fake.places[0].limit_yes_price == 400_000
    # portfolio shows the open intent with its size and filled amount
    p = read.get_portfolio("0x" + "1" * 40)
    assert p.read_ok and [o.intent for o in p.open_intents] == [x]

    assert fake.state("not-an-id") is None
    with pytest.raises(OrderNotSent, match="tx_id"):  # the real signer refuses a malformed id: nothing is sent
        orders.cancel(IntentId("not-an-id"), M)
    assert orders.cancel(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), M).status == "REJECTED"  # unknown id
    assert orders.cancel(x).status == "ACCEPTED"
    assert fake.state(x) == "CANCELED"
    assert [o.intent for o in read.get_book(M).orders] == [x]  # slow cancel: one more read shows it
    assert read.get_book(M).orders == ()
    again = orders.cancel(x)  # a non-live order answers its current state, not an error
    assert again.status == "ACCEPTED"

    fake.fail_next[w.GET_BOOK] = [503]  # a dropped read
    with pytest.raises(PrismReadError, match="HTTP 503"):
        read.get_book(M)
    fake.fail_next[w.GET_PORTFOLIO] = [503]
    assert read.get_portfolio("0x" + "1" * 40).read_ok is False


def test_buy_no_wire_price_is_yes_price(no_network: None) -> None:
    """R129: our BUY_NO price is the NO price paid; the wire carries limit_yes_price."""
    fake = fake_with_market()
    read, orders = clients(fake)
    i = orders.new_intent_id(NOW)
    orders.place(i, M, "BUY_NO", Micros(400_000), Shares(1_666_666))
    assert fake.places[-1].limit_yes_price == 600_000 and fake.places[-1].side == w.WIRE_SIDE_NO
    b = next(o for o in read.get_book(M).orders if o.intent == i)
    assert (b.side, b.price) == ("BUY_NO", 400_000)


def test_markets_read_through_fake(no_network: None) -> None:
    fake = fake_with_market()
    read, _ = clients(fake)
    assert list(read.get_markets()) == [MARKET]


def test_market_cache_refresh() -> None:
    """R26: markets and ticks come from the cache; a read older than metadata_refresh refetches."""
    calls: list[int] = []
    now = [NOW]

    class Inner:
        def get_markets(self) -> list[PrismMarket]:
            calls.append(1)
            return [PrismMarket(M, "t", "r", NOW, Micros(10_000 if len(calls) == 1 else 1_000))]

        def get_book(self, market: MarketId) -> object:
            return "book"

        def get_portfolio(self, evm: str) -> object:
            return "portfolio"

    c = MarketCache(Inner(), timedelta(minutes=30), clock=lambda: now[0])  # type: ignore[arg-type]
    assert c.tick(M) == 10_000 and len(calls) == 1
    now[0] = NOW + timedelta(minutes=29, seconds=59)
    assert c.tick(M) == 10_000 and len(c.get_markets()) == 1 and len(calls) == 1
    assert c.get_book(M) == "book" and c.get_book(M) == "book"  # books are never cached
    now[0] = NOW + timedelta(minutes=30)
    assert c.tick(M) == 1_000 and len(calls) == 2
    assert c.tick(MarketId("other")) is None


def test_login_keeps_jwt_in_memory(no_network: None) -> None:
    """R115/R123: an order before login gets 401 (REJECTED); after login the same call is accepted. The JWT is
    never in repr."""
    fake = fake_with_market(require_login=True)
    _, orders = clients(fake)
    i1 = orders.new_intent_id(NOW)
    assert orders.place(i1, M, "BUY_YES", Micros(300_000), Shares(1_000_000)).status == "REJECTED"
    orders.login()
    assert orders.logged_in and fake.jwt is not None and fake.jwt not in repr(orders)
    i2 = orders.new_intent_id(NOW)
    assert orders.place(i2, M, "BUY_YES", Micros(300_000), Shares(1_000_000)).status == "ACCEPTED"
    assert fake.requests[:3] == [w.CREATE_INTENT, w.GET_CHALLENGE, w.VERIFY_CHALLENGE]


class SpySigner(AllowlistSigner):
    def __init__(self) -> None:
        base = throwaway_signer()
        super().__init__(base._secrets, base.allow, base.cap, account_id=base.account_id)
        self.calls: list[SignRequest] = []

    def sign(self, req: SignRequest) -> bytes:
        self.calls.append(req)
        return super().sign(req)


def test_pending_wire_still_refuses_everything(no_network: None) -> None:
    """The refusing wire (no signer, no wire facts) signs and sends nothing."""
    seen: list[httpx.Request] = []
    http = httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(lambda r: seen.append(r) or
                                                                                httpx.Response(500)))
    signer = SpySigner()
    c = PrismOrdersClient(http, PendingOrderWire(), signer, OWN_ACCOUNT, "0x" + "1" * 40)
    with pytest.raises(WireFactsMissing, match="03w"):
        c.login()
    with pytest.raises(WireFactsMissing, match="place"):
        c.place(c.new_intent_id(NOW), M, "BUY_YES", Micros(400_000), Shares(1_000_000))
    with pytest.raises(WireFactsMissing, match="cancel"):
        c.cancel(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), M)
    assert seen == [] and signer.calls == [] and not c.logged_in


def test_live_place_before_login_sends_and_signs_nothing(no_network: None) -> None:
    """R123 (gate F1): with the real wire a place before login raises OrderNotSent before the request is built:
    zero HTTP requests and zero signer calls."""
    signer = SpySigner()
    fake = fake_with_market(require_login=True)
    _, orders = real_clients(fake, signer)
    with pytest.raises(OrderNotSent, match="login"):
        orders.place(orders.new_intent_id(NOW), M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    assert fake.requests == [] and signer.calls == [] and not orders.logged_in
    orders.login()
    assert orders.place(orders.new_intent_id(NOW), M, "BUY_YES", Micros(400_000), Shares(2_500_000)).status == "ACCEPTED"


def test_real_wire_sends_signed_login_place_and_cancel(no_network: None) -> None:
    """Through FakePrism with the real encoder: login, place and cancel carry signatures that verify under the
    signer's public key over the Hedera messages (fact sheet 2, 3.2, 4)."""
    from mercatrix.venue import prism_sig as ps

    signer = throwaway_signer()
    fake = fake_with_market(require_login=True)
    _, orders = clients(fake, signer)
    pub = signer.public_key()
    orders.login()
    assert orders.logged_in
    v = fake.verify_requests[0]
    pub.verify_ecdsa(base64.b64decode(v.signature, validate=True), ps.login_message(v.challenge))
    x = orders.new_intent_id(NOW)
    assert orders.place(x, M, "BUY_YES", Micros(400_000), Shares(2_500_000)).status == "ACCEPTED"
    pr = fake.place_requests[0]
    assert (pr.version, pr.chain_id, pr.deadline > 0, pr.collateral_cap) == (2, 295, True, 1_000_000)
    auth = ps.OrderAuth(pr.version, pr.chain_id, pr.verifying_contract, pr.evm_address, pr.market_id, pr.tx_id,
                        pr.side, pr.action, pr.limit_yes_price, pr.qty_shares, pr.collateral_cap, pr.deadline)
    pub.verify_ecdsa(base64.b64decode(pr.signature, validate=True), ps.order_message(ps.order_words(auth)))
    assert orders.cancel(x).status == "ACCEPTED"
    cr = fake.cancel_requests[0]
    pub.verify_ecdsa(base64.b64decode(cr.signature, validate=True), ps.cancel_message(x))
    assert (cr.public_key, cr.scheme) == (pr.public_key, 2) and pr.public_key == pub.to_string_ecdsa()


class _Chain:
    """FakeChain stand-in that records the order of the two cancel steps."""

    def __init__(self, log: list[str], status: str = "SUCCESS") -> None:
        self.log, self.status = log, status

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        self.log.append(f"chain:{intent}")
        return TxResult(tx=TxId("0.0.1-1-1" if self.status == "SUCCESS" else ""), status=self.status)  # type: ignore[arg-type]


def test_cancel_is_two_steps_in_order(no_network: None) -> None:
    """Fact sheet 4: the on-chain cancelAuthorization first, then the off-chain CancelPredictionIntent."""
    log: list[str] = []
    fake = fake_with_market()
    _, orders = clients(fake, chain=_Chain(log))  # type: ignore[arg-type]
    x = orders.new_intent_id(NOW)
    orders.place(x, M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    log.append("placed")
    assert orders.cancel(x).status == "ACCEPTED"
    assert log == ["placed", f"chain:{x}"] and fake.cancels == [x] and fake.state(x) == "CANCELED"
    assert orders.cancel(x).status == "ACCEPTED"  # step 1 is done once: a retry sends only step 2
    assert log == ["placed", f"chain:{x}"] and fake.cancels == [x, x]


@pytest.mark.parametrize(("chain_status", "expect"), [("UNKNOWN", "UNKNOWN"), ("FAILED", "REJECTED")])
def test_failed_or_unknown_chain_step_sends_no_off_chain_cancel(chain_status: str, expect: str,
                                                                 no_network: None) -> None:
    """A failed or unknown first step: no off-chain request, no retry; the ledger's cancel_not_working path
    (R134) owns what comes next."""
    log: list[str] = []
    fake = fake_with_market()
    _, orders = clients(fake, chain=_Chain(log, chain_status))  # type: ignore[arg-type]
    x = orders.new_intent_id(NOW)
    orders.place(x, M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    fake.requests.clear()
    r = orders.cancel(x)
    assert r.status == expect and len(log) == 1
    assert w.CANCEL_INTENT not in fake.requests and fake.state(x) == "OPEN"


def test_cancel_through_fake_chain_signs_the_allowed_call_and_failure_stops_step_two(no_network: None) -> None:
    """FakeChain with the real signer: step 1 is the one allowed Prism contract call; a failed write (R134
    cancel_not_working path) leaves the order open and sends no off-chain cancel."""
    from mercatrix.venue.fake import FakeChain

    signer = throwaway_signer()
    chain = FakeChain(signer=signer, account_id=OWN_ACCOUNT)
    fake = fake_with_market()
    _, orders = clients(fake, signer, chain=chain)
    x = orders.new_intent_id(NOW)
    orders.place(x, M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    chain.fail_writes = True
    assert orders.cancel(x).status == "REJECTED"
    assert chain.cancelled == [] and fake.cancels == [] and fake.state(x) == "OPEN"
    chain.fail_writes = False
    assert orders.cancel(x).status == "ACCEPTED"
    assert chain.cancelled == [x] and fake.cancels == [x] and fake.state(x) == "CANCELED"


@pytest.mark.parametrize(("resp", "expect"), [
    (httpx.Response(500), "UNKNOWN"),
    (httpx.Response(503), "UNKNOWN"),
    (httpx.Response(403), "REJECTED"),
    (httpx.Response(401), "REJECTED"),
    (httpx.Response(200, content=w.grpc_body(b"", status=14)), "UNKNOWN"),
    (httpx.Response(200, content=w.grpc_body(b"", status=3)), "REJECTED"),
    (httpx.Response(200, content=w.grpc_body(w.encode_std("no", 7))), "REJECTED"),
    (httpx.Response(200, content=w.grpc_body(w.encode_std("ok"))), "ACCEPTED"),
    (httpx.Response(200, content=b"\x00\x00"), "UNKNOWN"),
])
def test_classify(resp: httpx.Response, expect: str) -> None:
    assert classify(resp)[0] == expect


def test_transport_timeout_is_unknown(no_network: None) -> None:
    def boom(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=r)

    c = PrismOrdersClient(httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(boom)),
                          FakeOrderWire(), None, OWN_ACCOUNT, "0x" + "1" * 40)
    assert c.place(c.new_intent_id(NOW), M, "BUY_YES", Micros(1), Shares(1)).status == "UNKNOWN"


def test_seed_order_shows_seed_owner(no_network: None) -> None:
    fake = fake_with_market()
    fake.seed(M, [order("01a21f85-7676-7505-957a-962e3c1ac61c", "BUY_YES", 520_000)])
    read, _ = clients(fake)
    (o,) = read.get_book(M).orders
    assert (o.owner, o.price) == ("0.0.10942344", 520_000)


# --- ticket 28: the reply reason is kept (statuses stay as pinned above) ---------------------

_TOKEN = "Bearer eyJhbGciOiJIUzI1NiJ9.SECRETPAYLOAD.SECRETSIG"
_SIG_B64 = "c2lnbmF0dXJlLWJ5dGVzLXRoYXQtbXVzdC1uZXZlci1sZWFr"


def _cancel_client(handler):  # type: ignore[no-untyped-def]
    return PrismOrdersClient(httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(handler)),
                             FakeOrderWire(), None, OWN_ACCOUNT, "0x" + "1" * 40)


@pytest.mark.parametrize(("resp", "status", "needles"), [
    (httpx.Response(500), "UNKNOWN", ["http=500"]),
    (httpx.Response(503), "UNKNOWN", ["http=503"]),
    (httpx.Response(403), "REJECTED", ["http=403"]),
    (httpx.Response(200, content=w.grpc_body(b"", status=2, message="boom happened")), "UNKNOWN",
     ["http=200", "grpc-status=2", "boom happened"]),
    (httpx.Response(200, content=w.grpc_body(b"", status=3, message="bad%20market")), "REJECTED",
     ["grpc-status=3", "bad market"]),
    (httpx.Response(200, content=w.grpc_body(w.encode_std("no way", 7))), "REJECTED",
     ["error_code=7", "no way"]),
    (httpx.Response(200, content=w.frame(b"")), "UNKNOWN", ["http=200", "grpc-status=missing"]),
    (httpx.Response(200, content=b"\x00\x00"), "UNKNOWN", ["http=200", "undecodable"]),
])
def test_classify_keeps_a_reason(resp: httpx.Response, status: str, needles: list[str]) -> None:
    from mercatrix.venue.prism_orders import classify_with_reason

    st, _, reason = classify_with_reason(resp)
    assert st == status == classify(resp)[0]
    assert reason is not None and all(n in reason for n in needles)


def test_classify_accepted_has_no_reason() -> None:
    from mercatrix.venue.prism_orders import classify_with_reason

    assert classify_with_reason(httpx.Response(200, content=w.grpc_body(w.encode_std("ok"))))[2] is None


def test_reason_message_is_printable_and_cut() -> None:
    from mercatrix.venue.prism_orders import classify_with_reason

    msg = "a\x00b\x1b[31mc\nd" + "x" * 500
    reason = classify_with_reason(httpx.Response(200, content=w.grpc_body(b"", status=2, message=msg)))[2]
    assert reason is not None and reason.isprintable() and len(reason) < 300 and "\x1b" not in reason


def test_cancel_step2_reason_on_submit_result(no_network: None) -> None:
    def h(r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=w.grpc_body(b"", status=2, message="mirror lag"))

    c = _cancel_client(h)
    x = c.new_intent_id(NOW)
    res = c.cancel(x, M)
    assert res.status == "UNKNOWN" and res.reason is not None and "grpc-status=2" in res.reason
    assert "mirror lag" in res.reason


def test_transport_error_reason_is_the_type_name(no_network: None) -> None:
    def boom(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow secret-ish text", request=r)

    c = _cancel_client(boom)
    res = c.cancel(c.new_intent_id(NOW), M)
    assert res.status == "UNKNOWN" and res.reason == "ReadTimeout"

    def refuse(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope", request=r)

    c2 = _cancel_client(refuse)
    res2 = c2.cancel(c2.new_intent_id(NOW), M)
    assert res2.status == "REJECTED" and res2.reason == "ConnectError"


def test_reason_never_carries_header_token_or_signature(no_network: None) -> None:
    seen: list[httpx.Request] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, content=w.grpc_body(b"", status=2, message="odd"),
                              headers={"authorization": _TOKEN, "x-token": _TOKEN, "set-cookie": _TOKEN})

    class SigWire(FakeOrderWire):
        def cancel_request(self, f):  # type: ignore[no-untyped-def]
            return super().cancel_request(f) + _SIG_B64.encode()

    c = PrismOrdersClient(httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(h)),
                          SigWire(), None, OWN_ACCOUNT, "0x" + "1" * 40)
    c._jwt = _TOKEN
    x = c.new_intent_id(NOW)
    res = c.cancel(x, M)
    assert _SIG_B64 in seen[0].content.decode("latin-1")  # the request did carry the signature
    assert res.reason is not None
    for secret in (_TOKEN, "SECRETPAYLOAD", "SECRETSIG", "Bearer", _SIG_B64):
        assert secret not in res.reason
