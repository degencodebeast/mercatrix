"""Shared builders for the ticket 3 venue tests: FakePrism behind the real clients, throwaway signer."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
from hiero_sdk_python import PrivateKey

from mercatrix.domain import BookOrder, IntentId, MarketId, Micros, PrismMarket, Shares, Side, Usd
from mercatrix.secrets import Secrets
from mercatrix.venue.endpoints import PRISM_BASE_URL
from mercatrix.venue.fake import FakeOrderWire, FakePrism
from mercatrix.venue.prism_orders import PrismOrdersClient
from mercatrix.venue.prism_read import PrismReadHttp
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
}


def throwaway_signer() -> AllowlistSigner:
    """A signer over a key made here; it holds no funds and is never stored."""
    key = PrivateKey.generate("ed25519").to_string_der()
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=key), dict(ALLOW), Usd(4.0),  # type: ignore[arg-type]
                           account_id=OWN_ACCOUNT)


def http_over(fake: FakePrism) -> httpx.Client:
    return httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(fake))


def clients(fake: FakePrism, signer: AllowlistSigner | None = None) -> tuple[PrismReadHttp, PrismOrdersClient]:
    http = http_over(fake)
    read = PrismReadHttp(http, clock=lambda: NOW)
    orders = PrismOrdersClient(http, FakeOrderWire(), signer or throwaway_signer(), OWN_ACCOUNT, "0x" + "1" * 40)
    return read, orders


def order(intent: str, side: Side, price: int, owner: str = SEED, shares: int = 10_000_000) -> BookOrder:
    """price = paid for the side bought (BUY_NO: the NO price)."""
    return BookOrder(IntentId(intent), owner, side, Micros(price), Shares(shares), Shares(0), Shares(shares), None)


def fake_with_market(**kw: object) -> FakePrism:
    f = FakePrism(**kw)  # type: ignore[arg-type]
    f.markets.append(MARKET)
    return f
