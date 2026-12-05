"""R96: session and daily loss, folded from the Store fills and the current fair price F. Lane 1, ticket 4b.

loss = -(realized PnL + open positions marked at F) - fees. In YES-equivalent terms (a BUY_NO at p is a sale of YES
at 1 - p) every fill is a cash flow `-signed_shares * yes_price`, and the open position is `q * mark`, so
PnL = sum(cash flows) + q * mark - fees, with no cost-basis bookkeeping. Share cost is not loss: a fill at F is zero.

A market whose F is not current is never marked at zero loss: mark = F_last -/+ 2 u(age) (long/short YES), clipped to
[0, 1], with u from `pricer.u_at_age` (the one age formula, R117); a market that never had an F is marked at the
adverse bound (0 for a long, 1 for a short). The factor 2 is our own choice [I].

Windows (gate 04b F1): a window's loss is L(now) - L(window start), L the total above over ALL fills, so a position
carried into a window counts from its mark at the start. The start value L is a Store event: the `rearm` event
(`pnl_micros`) starts the session, a `loss_day` event (first tick of a UTC day) starts the day. A window with no
start event counts from zero (all history: conservative).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from mercatrix.domain import MICROS_PER_UNIT, LossView, MarketId, Usd, yes_price_of
from mercatrix.pricer import u_at_age

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.pricer import PriceBook
    from mercatrix.store import Store


@dataclass(frozen=True)
class _Fill:
    seq: int
    at: datetime
    market: MarketId
    q: int  # signed YES-equivalent micro-shares
    flow: int  # micro-USD: -q * yes price
    fee: int  # micro-USD


def _fills(store: Store) -> list[_Fill]:
    out: list[_Fill] = []
    seen: set[str] = set()
    for e in store.events("fill"):
        d = e.data
        fid = str(d["fill_id"])
        if fid in seen:
            continue
        seen.add(fid)
        side = "BUY_YES" if d["side"] == "BUY_YES" else "BUY_NO"
        shares = int(d["shares"])  # type: ignore[call-overload]
        q = shares if side == "BUY_YES" else -shares
        y = yes_price_of(side, int(d["price"]))  # type: ignore[arg-type,call-overload]
        out.append(_Fill(e.seq or 0, e.at, MarketId(str(d["market"])), q, round(-q * y / MICROS_PER_UNIT),
                         round(float(d["fee_usd"]) * MICROS_PER_UNIT)))  # type: ignore[arg-type]
    return out


def _mark(m: MarketId, q: int, prices: PriceBook, now: datetime, p: Policy) -> float:
    f = prices.latest(m)
    if f is None:
        return 0.0 if q > 0 else 1.0  # never had an F: the adverse bound
    age = max((now - f.at).total_seconds(), 0.0)
    if age < p.tick_s:
        return f.fair  # a current F: the market is marked at it, no widening
    widen = 2.0 * u_at_age(f, age, p)
    mark = f.fair - widen if q > 0 else f.fair + widen
    return min(1.0, max(0.0, mark))


def _pnl(fills: list[_Fill], prices: PriceBook, now: datetime, p: Policy) -> float:
    """L in micro-USD: cash flows + open positions at their mark - fees. Negative is a loss."""
    qs: dict[MarketId, int] = {}
    pnl = 0.0
    for f in fills:
        qs[f.market] = qs.get(f.market, 0) + f.q
        pnl += f.flow - f.fee
    for m, q in qs.items():
        if q != 0:
            pnl += q * _mark(m, q, prices, now, p)
    return pnl


def pnl_micros(store: Store, p: Policy, prices: PriceBook, now: datetime) -> int:
    return round(_pnl(_fills(store), prices, now, p))


def day_text(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m-%d")


def _start(e: object) -> float:
    v = getattr(e, "data", {}).get("pnl_micros")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def loss_view(store: Store, p: Policy, prices: PriceBook, now: datetime) -> LossView:
    pnl = _pnl(_fills(store), prices, now, p)
    session0 = _start(max(store.events("rearm"), key=lambda e: e.seq or 0, default=None))
    today = day_text(now)
    days = [e for e in store.events("loss_day") if e.data.get("day") == today]
    day0 = _start(days[-1]) if days else 0.0
    return LossView(
        session_usd=Usd(max(0.0, -(pnl - session0)) / MICROS_PER_UNIT),
        daily_usd=Usd(max(0.0, -(pnl - day0)) / MICROS_PER_UNIT),
        rebuilt_at=now,
    )
