"""Operator commands for builder steps B4 and B6 (R115). Each needs --yes. Lane 1, ticket 3.

`python -m mercatrix.ops approve --usd 4 --yes`: the USDC allowance to the Prism contract through
Chain.approve_usdc and the AllowlistSigner; refuses more than the capital cap (the signer also refuses any
amount other than the cap).
`python -m mercatrix.ops canary --market <id> --yes`: Prism login, one USD 1 BUY_YES maker bid at least 2 ticks
below the best bid after the would_cross check, then its cancel (on-chain first, then off-chain).
Both print ids and links only: never a key, a JWT or a signature. No PRISM_JWT secret exists (R83, R115).
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from mercatrix.domain import (
    MICROS_PER_UNIT,
    IntentId,
    MarketId,
    Micros,
    SubmitResult,
    TxId,
    TxResult,
    Usd,
    to_micro_shares,
    usd_micros,
    yes_price_of,
)
from mercatrix.executor import would_cross
from mercatrix.venue.endpoints import hashscan_tx_link, prism_market_link
from mercatrix.venue.prism_orders import is_pending_reason

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets
    from mercatrix.venue.chain import Chain
    from mercatrix.venue.prism_orders import PrismOrders
    from mercatrix.venue.prism_read import PrismRead

CANARY_USD = Usd(1.0)
CANARY_TICKS_BELOW = 2
CANARY_WAIT_CAP_S = 60.0  # ticket 30: the canary waits this long for the mirror, then reports and stops
CANARY_WAIT_STEP_S = 3.0


class OpsRefused(Exception):
    """The command did nothing. Names the rule, never a secret."""


def ops_approve(
    rt: RuntimeConfig, p: Policy, secrets: Secrets, usd: Usd, yes: bool, chain: Chain | None = None,
    out: Callable[[str], None] = print, **venue_kw: Any,
) -> TxResult:
    """B4: one USDC approve to the Prism contract. Refused without --yes, above the cap, or at zero."""
    if not yes:
        raise OpsRefused("ops approve needs --yes")
    if usd_micros(usd) <= 0:
        raise OpsRefused("ops approve: the amount must be positive")
    if usd_micros(usd) > usd_micros(p.capital_cap_usd):
        raise OpsRefused(f"ops approve: USD {usd:g} is more than the capital cap USD {p.capital_cap_usd:g}")
    if chain is None:
        from mercatrix.venue import make_venue

        _, _, chain, _, _ = make_venue(p, rt, secrets, **venue_kw)  # tests: mirror_transport, hedera_client_factory
    r = chain.approve_usdc(usd)
    out(f"approve {r.status} tx {r.tx or '-'}")
    if r.tx:
        out(hashscan_tx_link(rt.hedera_network, r.tx))
    return r


def _cancel_with_evidence(
    orders: PrismOrders, intent: IntentId, market: MarketId, out: Callable[[str], None],
    sleep: Callable[[float], None], wait_cap_s: float, wait_step_s: float,
) -> SubmitResult:
    """The one fixed cancel path of the canary and `ops cancel`: step 1, then step 2 once the mirror shows the
    on-chain cancel (blocking here, up to the cap, printing each wait), with the same evidence lines."""
    cancelled = orders.cancel(intent, market)
    out(f"cancel {cancelled.status} intent {intent}")
    finish = getattr(orders, "finish_cancel", None)
    waited = 0.0
    while is_pending_reason(cancelled.reason) and finish is not None:  # ticket 30: the canary may block, up to the cap
        if waited >= wait_cap_s:
            out(f"cancel gave up waiting {wait_cap_s:g} s: the on-chain cancel is not on the mirror; step 2 not sent")
            break
        out(f"cancel waiting {waited:g} s for the on-chain cancel on the mirror (cap {wait_cap_s:g} s)")
        sleep(wait_step_s)
        waited += wait_step_s
        done = finish(intent)
        if done is not None:
            cancelled = done
            out(f"cancel {cancelled.status} intent {intent} (step 2 after {waited:g} s)")
            if cancelled.reason:
                out(f"cancel reason: {cancelled.reason}")
        for _, detail in (getattr(orders, "take_halts", None) or (list))():
            out(f"cancel stopped: {detail}")
            cancelled = SubmitResult(intent=intent, tx=None, status="UNKNOWN", reason=detail)
    if cancelled.reason:
        out(f"cancel reason: {cancelled.reason}")
    step1 = getattr(orders, "last_chain_result", None)  # the step-1 receipt; a tx id is public, never a key
    if step1 is not None and step1.tx:
        out(f"cancel step 1 tx: {step1.tx}")
    return cancelled


def ops_canary(
    rt: RuntimeConfig, p: Policy, secrets: Secrets, market: MarketId, yes: bool,
    read: PrismRead | None = None, orders: PrismOrders | None = None, out: Callable[[str], None] = print,
    now: datetime | None = None, sleep: Callable[[float], None] = time.sleep, wait_cap_s: float = CANARY_WAIT_CAP_S,
    wait_step_s: float = CANARY_WAIT_STEP_S,
) -> tuple[IntentId, TxResult]:
    """B6: login, one USD 1 maker bid >= 2 ticks below the best bid (would_cross checked), then cancel it."""
    if not yes:
        raise OpsRefused("ops canary needs --yes")
    if read is None or orders is None:
        from mercatrix.venue import make_venue

        read, orders, _, _, _ = make_venue(p, rt, secrets)
    orders.login()  # before any order (R123)
    tick = next((m.tick for m in read.get_markets() if m.market == market), None)
    if tick is None:
        raise OpsRefused(f"ops canary: market {market} is not listed")
    book = read.get_book(market)
    bids = [yes_price_of(o.side, o.price) for o in book.orders if o.side == "BUY_YES"]
    if not bids:
        raise OpsRefused("ops canary: the book has no bid to stay below")
    price = Micros((max(bids) // tick - CANARY_TICKS_BELOW) * tick)
    if not tick <= price <= MICROS_PER_UNIT - tick:
        raise OpsRefused("ops canary: no price 2 ticks below the best bid inside the tick band")
    if would_cross("BUY_YES", price, book):
        raise OpsRefused("ops canary: the bid would cross; nothing sent")
    shares = to_micro_shares(CANARY_USD, "BUY_YES", price)
    intent = orders.new_intent_id(now or datetime.now(UTC))
    placed = orders.place(intent, market, "BUY_YES", price, shares)
    out(f"place {placed.status} intent {intent}")
    if placed.status == "REJECTED":  # known not placed: nothing to cancel
        out(prism_market_link(market))
        return intent, TxResult(tx=TxId(""), status="FAILED")
    # ACCEPTED, or UNKNOWN (the order may rest, gate L4): cancel by id either way.
    cancelled = _cancel_with_evidence(orders, intent, market, out, sleep, wait_cap_s, wait_step_s)
    out(prism_market_link(market))
    ok = placed.status == "ACCEPTED" and cancelled.status == "ACCEPTED"
    return intent, TxResult(tx=TxId(""), status="SUCCESS" if ok else "UNKNOWN")  # unconfirmed is never success


def ops_cancel(
    rt: RuntimeConfig, p: Policy, secrets: Secrets, market: MarketId, intent: IntentId, yes: bool,
    read: PrismRead | None = None, orders: PrismOrders | None = None, out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep, wait_cap_s: float = CANARY_WAIT_CAP_S,
    wait_step_s: float = CANARY_WAIT_STEP_S,
) -> TxResult:
    """Cancel one resting order of ours by id, through the same fixed path as the canary. Refuses without --yes,
    when the order is not on the market's book (nothing to do), and when the book shows it under another
    account (never cancels a foreign order)."""
    if not yes:
        raise OpsRefused("ops cancel needs --yes")
    if read is None or orders is None:
        from mercatrix.venue import make_venue

        read, orders, _, _, _ = make_venue(p, rt, secrets)
    orders.login()  # before any request that signs (R123)
    book = read.get_book(market)
    row = next((o for o in book.orders if o.intent == intent), None)
    if row is None:
        raise OpsRefused(f"ops cancel: intent {intent} is not on the book of market {market}; nothing to cancel")
    if row.owner != (rt.account_id or ""):
        raise OpsRefused(f"ops cancel: intent {intent} belongs to another account; refused")
    out(f"cancel start intent {intent}")
    cancelled = _cancel_with_evidence(orders, intent, market, out, sleep, wait_cap_s, wait_step_s)
    out(prism_market_link(market))
    return TxResult(tx=TxId(""), status="SUCCESS" if cancelled.status == "ACCEPTED" else "UNKNOWN")


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m mercatrix.ops approve --usd 4 --yes` | `canary --market <id> --yes` | `cancel --market <id> --intent <id> --yes`."""
    from mercatrix.policy import load_policy
    from mercatrix.runtime import ConfigMissing, load_runtime
    from mercatrix.secrets import SecretsMissing, load_secrets
    from mercatrix.venue.prism_wire import OrderNotSent

    ap = argparse.ArgumentParser(prog="python -m mercatrix.ops", description="Builder steps B4 and B6 (R115).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("approve", help="USDC allowance to the Prism contract (B4)")
    a.add_argument("--usd", type=float, required=True)
    a.add_argument("--yes", action="store_true")
    c = sub.add_parser("canary", help="one USD 1 maker bid below the best bid, then cancel (B6)")
    c.add_argument("--market", required=True)
    c.add_argument("--yes", action="store_true")
    k = sub.add_parser("cancel", help="cancel one resting order of ours by id (same fixed path as the canary)")
    k.add_argument("--market", required=True)
    k.add_argument("--intent", required=True)
    k.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    try:
        rt = load_runtime("kit")
        p, _ = load_policy(rt.policy_path)
        secrets = load_secrets("kit", rt.mode)
        if args.cmd == "approve":
            r = ops_approve(rt, p, secrets, Usd(args.usd), args.yes)
            return 0 if r.status == "SUCCESS" else 1
        if args.cmd == "cancel":
            cr = ops_cancel(rt, p, secrets, MarketId(args.market), IntentId(args.intent), args.yes)
            return 0 if cr.status == "SUCCESS" else 1
        _, tr = ops_canary(rt, p, secrets, MarketId(args.market), args.yes)
        return 0 if tr.status == "SUCCESS" else 1
    except (OpsRefused, ConfigMissing, SecretsMissing, OrderNotSent, ValueError) as e:
        print(f"mercatrix ops: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
