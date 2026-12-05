"""R25 FakePrism contract, R26 market cache, R115/R123 login and JWT in memory, and the LIVE refusal of the real
order wire until ticket 03w (no request can be signed or sent)."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from venue_fakes import MARKET, NOW, OWN_ACCOUNT, M, clients, fake_with_market, order, throwaway_signer

from mercatrix.domain import IntentId, MarketId, Micros, PrismMarket, Shares
from mercatrix.venue import prism_wire as w
from mercatrix.venue.endpoints import PRISM_BASE_URL
from mercatrix.venue.fake import FakeOrderWire
from mercatrix.venue.prism_orders import PendingOrderWire, PrismOrdersClient, WireFactsMissing, classify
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
    assert orders.cancel(IntentId("not-an-id"), M).status == "REJECTED"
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


def test_live_wire_refuses_until_03w(no_network: None) -> None:
    """Until ticket 03w the real wire refuses every login, place and cancel before any request is built, signed
    or sent; the error names the missing facts."""
    seen: list[httpx.Request] = []
    http = httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(lambda r: seen.append(r) or
                                                                                httpx.Response(500)))
    signer = SpySigner()
    c = PrismOrdersClient(http, PendingOrderWire(), signer, OWN_ACCOUNT, "0x" + "1" * 40)
    with pytest.raises(WireFactsMissing, match="03w") as e:
        c.login()
    assert "CreatePredictionIntent" in str(e.value) and "VerifyChallenge" in str(e.value)
    with pytest.raises(WireFactsMissing, match="place"):
        c.place(c.new_intent_id(NOW), M, "BUY_YES", Micros(400_000), Shares(1_000_000))
    with pytest.raises(WireFactsMissing, match="cancel"):
        c.cancel(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), M)
    assert seen == [] and signer.calls == [] and not c.logged_in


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
