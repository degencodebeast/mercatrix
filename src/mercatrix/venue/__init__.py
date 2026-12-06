"""Prism venue. Split on purpose: prism_read (no keys) and prism_orders (only executor, ops, kit and this package
import it, R7). `make_venue` is the one place that wires the venue for a mode:

- PAPER (Q-03-6, Q-06-2): READS go to live Prism through the real reader, behind an allowlist of read paths
  (`ReadOnlyTransport`: GetBook, GetMarkets, GetMarketById, GetUserPortfolio; anything else is refused before a
  request is sent). ORDERS go to FakePrism through the real order client (httpx MockTransport). The read side is
  an OVERLAY (Q-06-4, `PaperOverlayRead`): live markets and book rows with our FakePrism orders laid over them;
  every own-account read (our rows, GetUserPortfolio) comes from FakePrism, so reconcile and the startup cancel-all
  never touch the live account. No fills are simulated. The chain is FakeChain. No key (secrets.py gives PAPER
  none), no signature and no chain client in PAPER. `PAPER_READ_TRANSPORT` is the test seam for the read side (tests give a MockTransport).
- LIVE: PrismReadHttp and PrismOrdersClient on the Prism endpoint, HieroChain on the mirror node and the SDK.
  The LIVE order wire is `PrismOrderWire` (ticket 03w): login, place and cancel signatures all go through the
  AllowlistSigner; a cancel is the on-chain `cancel_authorization` first, then the off-chain request.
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


def _live_read_transport() -> httpx.BaseTransport:
    import httpx

    return httpx.HTTPTransport()


PAPER_READ_TRANSPORT: Callable[[], httpx.BaseTransport] = _live_read_transport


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
    from mercatrix.venue.endpoints import PRISM_BASE_URL
    from mercatrix.venue.fake import FakeChain, FakeOrderWire, FakePrism
    from mercatrix.venue.prism_order_wire import PrismOrderWire
    from mercatrix.venue.prism_orders import PrismOrdersClient
    from mercatrix.venue.prism_read import (
        MarketCache,
        PaperOverlayRead,
        PrismReadHttp,
        ReadOnlyTransport,
    )
    from mercatrix.venue.prism_sig import long_zero_address
    from mercatrix.venue.prism_wire import OrderWire
    from mercatrix.venue.refusal import VenueRefusal
    from mercatrix.venue.signer import AllowlistSigner

    allow: dict[TxKind, str] = {
        "token_approve_usdc": p.usdc_token_id,
        "contract_call_prism": p.prism_contract_id,
        "topic_message_submit": rt.hcs_topic_id or "",  # PAPER: empty -> every topic message refused
        "prism_login_challenge": "prism",
        "prism_order_intent": long_zero_address(p.prism_contract_id),  # the verifying contract of the order struct
        "prism_cancel_intent": "prism",
    }
    signer = AllowlistSigner(secrets, allow, p.capital_cap_usd, account_id=rt.account_id or "")  # none -> ValueError
    normalizer = AccountNormalizer(rt.mirror_base_url, p.net_timeout_s, transport=mirror_transport)
    account = rt.account_id or ""
    chain: Chain
    wire: OrderWire
    read_transport = transport
    if p.mode == "PAPER":
        fake = FakePrism(account_id=account or "0.0.0")  # our paper orders only; markets and rows are live
        order_transport: httpx.BaseTransport | None = httpx.MockTransport(fake)
        read_transport = ReadOnlyTransport(transport or PAPER_READ_TRANSPORT())  # live reads, read paths only
        wire = FakeOrderWire()
        chain = FakeChain(account_id=account or "0.0.0", usdc_token_id=p.usdc_token_id,
                          prism_contract_id=p.prism_contract_id)
    else:
        from mercatrix.venue.chain import HieroChain

        order_transport = transport
        wire = PrismOrderWire(signer, long_zero_address(p.prism_contract_id))
        hiero = HieroChain(rt.hedera_network, account, rt.mirror_base_url, p.usdc_token_id, p.prism_contract_id,
                           p.capital_cap_usd, signer, p.net_timeout_s, transport=mirror_transport,
                           client_factory=hedera_client_factory)  # None: the SDK Client for rt.hedera_network
        signer.key_type_source = hiero.key_type
        chain = hiero
    read_http = httpx.Client(base_url=PRISM_BASE_URL, timeout=p.net_timeout_s, transport=read_transport)
    order_http = httpx.Client(base_url=PRISM_BASE_URL, timeout=p.net_timeout_s, transport=order_transport)
    refusal = VenueRefusal()  # one 403/429 flag for every Prism client of this process
    live_read: PrismRead = PrismReadHttp(read_http, owner_of=normalizer.to_account_id, refusal=refusal)
    if p.mode == "PAPER":
        live_read = PaperOverlayRead(live_read, PrismReadHttp(order_http, refusal=refusal))  # own rows: FakePrism
    read = MarketCache(live_read, p.metadata_refresh)
    orders = PrismOrdersClient(order_http, wire, signer, account, rt.evm_address or "",
                               chain=chain if p.mode != "PAPER" else None, refusal=refusal)
    tracker = BookTracker(owner_of=normalizer.to_account_id, start_window=timedelta(seconds=p.tick_s))
    return read, orders, chain, signer, tracker
