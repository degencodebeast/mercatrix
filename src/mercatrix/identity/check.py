"""identity_check and ref_requests. Lane 2, ticket 8. Stubs give the R90 walking path."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from mercatrix.domain import IdentityResult, PrismMarket, RefMarket, RefRequest
from mercatrix.identity.rules import RuleBook
from mercatrix.walking_path import WALKING_IDENTITY, WALKING_MARKET, WALKING_REQUEST

if TYPE_CHECKING:
    from mercatrix.store import Store

STUB = True


def identity_check(
    m: PrismMarket, refs: Sequence[RefMarket], book: RuleBook, store: Store | None
) -> list[IdentityResult]:
    """Stub: the recorded ADJUSTABLE result (Prism BTC -> Deribit) for the walking-path market only."""
    return [WALKING_IDENTITY] if m.market == WALKING_MARKET else []


def ref_requests(results: Sequence[IdentityResult]) -> list[RefRequest]:
    """Stub: the one recorded RefRequest when the walking-path result is present."""
    return [WALKING_REQUEST] if WALKING_IDENTITY in results else []
