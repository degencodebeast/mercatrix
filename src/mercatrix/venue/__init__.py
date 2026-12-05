"""Prism venue. Split on purpose: prism_read (no keys) and prism_orders (only executor imports it)."""

from __future__ import annotations

from typing import TYPE_CHECKING

STUB = True

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets
    from mercatrix.venue.book import BookTracker
    from mercatrix.venue.chain import Chain
    from mercatrix.venue.prism_orders import PrismOrders
    from mercatrix.venue.prism_read import PrismRead
    from mercatrix.venue.signer import AllowlistSigner


def make_venue(
    p: Policy, rt: RuntimeConfig, secrets: Secrets
) -> tuple[PrismRead, PrismOrders, Chain, AllowlistSigner, BookTracker]:
    """PAPER: FakePrism, FakeChain (ticket 3). Stub: walking-path read, refusing orders, chain and signer."""
    from mercatrix.venue.book import BookTracker
    from mercatrix.venue.chain import StubChain
    from mercatrix.venue.prism_orders import StubPrismOrders
    from mercatrix.venue.prism_read import StubPrismRead
    from mercatrix.venue.signer import AllowlistSigner

    allow = {
        "token_approve_usdc": p.usdc_token_id,
        "contract_call_prism": p.prism_contract_id,
        "topic_message_submit": rt.hcs_topic_id or "",
        "prism_login_challenge": "prism",
    }
    signer = AllowlistSigner(secrets, allow, p.capital_cap_usd)  # type: ignore[arg-type]
    return StubPrismRead(), StubPrismOrders(), StubChain(), signer, BookTracker()
