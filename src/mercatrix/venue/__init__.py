"""Prism venue. Split on purpose: prism_read (no keys) and prism_orders (only executor, ops, kit and this package
import it, R7). `make_venue` is the one place that wires the venue for a mode:

- PAPER: reads and orders go to FakePrism through the real clients (httpx MockTransport); FakePrism's own
  markets and foreign book come from the walking path (`StubPrismRead`); the chain is FakeChain. Nothing leaves
  the process.
- LIVE: PrismReadHttp and PrismOrdersClient on the Prism endpoint, HieroChain on the mirror node and the SDK.
  The LIVE order wire is `PendingOrderWire` until ticket 03w: every login, place and cancel is refused before a
  request is built, signed or sent, so a LIVE start stops at login.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx

    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets
    from mercatrix.venue.book import BookTracker
    from mercatrix.venue.chain import Chain, HederaClient
    from mercatrix.venue.prism_orders import PrismOrders
    from mercatrix.venue.prism_read import PrismRead
    from mercatrix.venue.signer import AllowlistSigner, TxKind


def make_venue(
    p: Policy,
    rt: RuntimeConfig,
    secrets: Secrets,
    transport: httpx.BaseTransport | None = None,
    mirror_transport: httpx.BaseTransport | None = None,
    hedera_client_factory: Callable[[], HederaClient] | None = None,
) -> tuple[PrismRead, PrismOrders, Chain, AllowlistSigner, BookTracker]:
    from datetime import timedelta

    import httpx

    from mercatrix.venue.accounts import AccountNormalizer
    from mercatrix.venue.book import BookTracker
    from mercatrix.venue.chain import HieroChain
    from mercatrix.venue.endpoints import PRISM_BASE_URL
    from mercatrix.venue.fake import FakeChain, FakeOrderWire, FakePrism
    from mercatrix.venue.prism_orders import PendingOrderWire, PrismOrdersClient
    from mercatrix.venue.prism_read import MarketCache, PrismReadHttp, StubPrismRead
    from mercatrix.venue.prism_wire import OrderWire
    from mercatrix.venue.signer import AllowlistSigner

    allow: dict[TxKind, str] = {
        "token_approve_usdc": p.usdc_token_id,
        "contract_call_prism": p.prism_contract_id,
        "topic_message_submit": rt.hcs_topic_id or "",  # PAPER: empty -> every topic message refused
        "prism_login_challenge": "prism",
    }
    signer = AllowlistSigner(secrets, allow, p.capital_cap_usd, account_id=rt.account_id or "")  # none -> ValueError
    normalizer = AccountNormalizer(rt.mirror_base_url, p.net_timeout_s, transport=mirror_transport)
    account = rt.account_id or ""
    chain: Chain
    wire: OrderWire
    if p.mode == "PAPER":
        fake = FakePrism(upstream=StubPrismRead(), account_id=account or "0.0.0")
        transport = transport or httpx.MockTransport(fake)
        wire = FakeOrderWire()
        chain = FakeChain(account_id=account or "0.0.0", usdc_token_id=p.usdc_token_id,
                          prism_contract_id=p.prism_contract_id)
    else:
        wire = PendingOrderWire()
        hiero = HieroChain(rt.hedera_network, account, rt.mirror_base_url, p.usdc_token_id, p.prism_contract_id,
                           p.capital_cap_usd, signer, p.net_timeout_s, transport=mirror_transport,
                           client_factory=hedera_client_factory)  # None: the SDK Client for rt.hedera_network
        signer.key_type_source = hiero.key_type
        chain = hiero
    http = httpx.Client(base_url=PRISM_BASE_URL, timeout=p.net_timeout_s, transport=transport)
    read = MarketCache(PrismReadHttp(http, owner_of=normalizer.to_account_id), p.metadata_refresh)
    orders = PrismOrdersClient(http, wire, signer, account, rt.evm_address or "")
    tracker = BookTracker(owner_of=normalizer.to_account_id, start_window=timedelta(seconds=p.tick_s))
    return read, orders, chain, signer, tracker
