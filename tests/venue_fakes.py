"""Shared builders for the ticket 3 venue tests: FakePrism behind the real clients, throwaway signer."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from hiero_sdk_python import PrivateKey

from mercatrix.domain import BookOrder, IntentId, MarketId, Micros, PrismMarket, Shares, Side, Usd
from mercatrix.secrets import Secrets
from mercatrix.venue.chain import Chain
from mercatrix.venue.endpoints import PRISM_BASE_URL
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_order_wire import PrismOrderWire
from mercatrix.venue.prism_orders import PrismOrdersClient
from mercatrix.venue.prism_read import PrismReadHttp
from mercatrix.venue.prism_sig import long_zero_address
from mercatrix.venue.refusal import VenueRefusal
from mercatrix.venue.signer import AllowlistSigner

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
M = MarketId("01a21f39-d771-70ef-944d-5abc2cf85d99")
SEED = "0.0.10942344"
OWN_ACCOUNT = "0.0.1001"
MARKET = PrismMarket(M, "BTC above 60k on Dec 16", "rules", datetime(2026, 12, 16, 18, tzinfo=UTC), Micros(10_000))
ALLOW = {
    "token_approve_usdc": "0.0.456858",
    "contract_call_prism": "0.0.10942279",
    "topic_message_submit": "0.0.11735488",
    "prism_login_challenge": "prism",
    "prism_order_intent": long_zero_address("0.0.10942279"),
    "prism_cancel_intent": "prism",
}


def throwaway_signer() -> AllowlistSigner:
    """A signer over a key made here; it holds no funds and is never stored."""
    key = PrivateKey.generate_ecdsa().to_string_der()  # Prism signatures need an ECDSA key
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=key), dict(ALLOW), Usd(4.0),  # type: ignore[arg-type]
                           account_id=OWN_ACCOUNT)


def http_over(fake: FakePrism) -> httpx.Client:
    return httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(fake))


def real_clients(fake: FakePrism, signer: AllowlistSigner | None = None, chain: Chain | None = None,
                 requires_login: bool = True) -> tuple[PrismReadHttp, PrismOrdersClient]:
    """The production shape: real wire and signer on FakePrism; a place needs a login first (R123)."""
    http = http_over(fake)
    refusal = VenueRefusal()
    read = PrismReadHttp(http, clock=lambda: NOW, refusal=refusal)
    signer = signer or throwaway_signer()
    wire = PrismOrderWire(signer, long_zero_address("0.0.10942279"), requires_login=requires_login)  # real encoder; FakePrism reads it
    evm = "0x" + signer.prism_identity()[1]
    return read, PrismOrdersClient(http, wire, signer, OWN_ACCOUNT, evm, chain=chain, refusal=refusal)


def clients(fake: FakePrism, signer: AllowlistSigner | None = None, chain: Chain | None = None
            ) -> tuple[PrismReadHttp, PrismOrdersClient]:
    """Like `real_clients`, for tests that place without logging in first (FakePrism needs no login)."""
    return real_clients(fake, signer, chain, requires_login=False)


def order(intent: str, side: Side, price: int, owner: str = SEED, shares: int = 10_000_000) -> BookOrder:
    """price = paid for the side bought (BUY_NO: the NO price)."""
    return BookOrder(IntentId(intent), owner, side, Micros(price), Shares(shares), Shares(0), Shares(shares), None)


def fake_with_market(**kw: object) -> FakePrism:
    f = FakePrism(**kw)  # type: ignore[arg-type]
    f.markets.append(MARKET)
    return f


def paper_order_fakes(monkeypatch: Any, read: FakePrism | None = None) -> list[FakePrism]:
    """PAPER make_venue (Q-06-2) reads Prism through its `transport` and sends our paper orders to a FakePrism it
    makes itself. This routes the reads to `read` (default: the walking-path FakePrism) and returns the list that
    receives each order FakePrism make_venue makes; after agent.build, `[-1]` is the one holding our orders."""
    from mercatrix import venue as venue_mod
    from mercatrix.venue import fake as fake_mod
    from mercatrix.venue.prism_read import StubPrismRead

    reads = read if read is not None else FakePrism(upstream=StubPrismRead())
    made: list[FakePrism] = []
    real_cls = fake_mod.FakePrism

    def capture(*a: Any, **k: Any) -> FakePrism:
        f = real_cls(*a, **k)
        made.append(f)
        return f

    real_venue = venue_mod.make_venue
    monkeypatch.setattr(fake_mod, "FakePrism", capture)
    monkeypatch.setattr(venue_mod, "make_venue",
                        lambda p, rt, s, **k: real_venue(p, rt, s, transport=httpx.MockTransport(reads)))
    return made
