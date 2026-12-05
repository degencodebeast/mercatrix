"""The one strategy. Pure (ADR 0001, R62): no I/O, no clock, no randomness, no import of prism_orders.
Lane 2, ticket 9.

decide() gives, per market: Refuse (no SAME/ADJUSTABLE reference left, R60; or no finite F,
`no_usable_reference`), Quote, Reprice (cancel phase,
then place phase when the ledger says `ready`, R23, R66), or Hold (repricing, would_cross,
outside_tick_band, venue_seed, take_path_off, check_mapping, ...). Never Pull (the RiskGate owns Pulls)
and never Take (the Take path is below the cut line, R65). A Seed account's order is never taken (R64).

Take-slot priority (scene 4): Take > non-Seed Hold > venue_seed Hold; one take-slot Decision per market.
HBAR and SAUCE Decisions carry the hedge line in `why` (R119).
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    LIVE_STATES,
    MICROS_PER_UNIT,
    RESUME_WAIT,  # R134(a): one code shared with the RiskGate's resume counter
    BookOrder,
    Decision,
    DecisionKind,
    FairPrice,
    IdentityResult,
    MarketView,
    MatchClass,
    Micros,
    OrderState,
    OwnOrder,
    Prob,
    QuotePair,
    Shares,
    Side,
    StalenessProof,
    Strategy,
    TakeOrder,
    Usd,
    exposure_usd,
    yes_price_of,
)
from mercatrix.feeds.keys import FED_SLUG, KALSHI_FED_H0
from mercatrix.identity.check import refuse_code
from mercatrix.identity.rules import classify
from mercatrix.pricer import u_at_age
from mercatrix.records import WHY_MAX_BYTES, cut_encoded, encoded_len
from mercatrix.venue.prism_wire import uuid7_time

if TYPE_CHECKING:
    from mercatrix.policy import Policy, ScheduledEvent

BAND_LO = Prob(0.05)  # R12, story 43: F below 5c -> no bid; above 95c -> no ask
BAND_HI = Prob(0.95)
_USABLE = (MatchClass.SAME, MatchClass.ADJUSTABLE)

# Hold and Refuse codes this module makes (Refuse codes come from identity.check.refuse_code).
NO_FAIR = "no_fair_price"
NO_USABLE_REFERENCE = "no_usable_reference"
OUTSIDE_TICK_BAND = "outside_tick_band"
WOULD_CROSS = "would_cross"
REPRICING = "repricing"
CANCEL_PENDING = "cancel_pending"
RESTING = "resting"
VENUE_SEED = "venue_seed"
TAKE_PATH_OFF = "take_path_off"
CHECK_MAPPING = "check_mapping"
BAD_TICK = "bad_tick"
FED_SIDE_UNPROVEN = "fed_side_unproven"  # R135
LIVE_ORDER_CANCEL = "live_order_cancel"  # R134: the exit step's own Hold when no Refuse/Hold can carry it


# --- unit helpers (the only places that read an order's price or size) -----------------------


def yes_price(side: Side, price: Micros) -> Micros:
    """An order's YES price (domain.yes_price_of, R129): BUY_NO at p offers YES at 1 - p."""
    return yes_price_of(side, price)


def size_x_gap(o: BookOrder, gap: float) -> Usd:
    """R64 `sxg`: what the order's remaining shares lose at F. Each share pays USD 1 at resolution, so the loss
    is shares x gap (gap in probability)."""
    return Usd(o.remaining / MICROS_PER_UNIT * gap)


def take_cost(o: BookOrder, our_side: Side, our_price: Micros) -> Usd:
    """USD cost of taking all the order's remaining shares on our side at our price (domain.exposure_usd)."""
    return exposure_usd(Shares(o.remaining), our_side, yes_price_of(our_side, our_price))


def _c(x: float) -> str:
    """A probability as cents, for reasons."""
    return f"{x * 100:.1f}c"


def _mc(m: Micros) -> str:
    return f"{m / 10_000:g}c"


# --- pricing rules ----------------------------------------------------------------------------


def half_spread(f: FairPrice, p: Policy, event_add: Prob) -> Prob:
    """R67: delta = max(delta_min, a*u + b*sigma_F*sqrt(T_cancel) + event_add)."""
    return Prob(max(p.delta_min, p.a_u * f.u + p.b_sigma * f.sigma_f * p.t_cancel_s**0.5 + event_add))


def _floor_tick(x: float, tick: int) -> int:
    return (round(x * MICROS_PER_UNIT) // tick) * tick


def _ceil_tick(x: float, tick: int) -> int:
    return -((-round(x * MICROS_PER_UNIT)) // tick) * tick


@dataclasses.dataclass(frozen=True)
class _Sides:
    bid: Micros | None
    ask: Micros | None
    band_dropped: tuple[str, ...]  # "bid" / "ask" dropped by the tick band (R12)


def _band_sides(f: FairPrice, delta: Prob, q: Usd, p: Policy, tick: Micros) -> _Sides:
    """Rounded prices away from F (bid down, ask up), each inside [tick, 1 - tick] or dropped, never clamped.
    F below BAND_LO has no bid; F above BAND_HI has no ask (R12)."""
    center = f.fair - p.psi * q
    bid = _floor_tick(center - delta, tick)
    ask = _ceil_tick(center + delta, tick)
    if bid >= ask:
        ask = bid + tick  # only when 2*delta is below one micro: widen, never narrow
    lo, hi = tick, MICROS_PER_UNIT - tick
    dropped: list[str] = []
    b: Micros | None = Micros(bid)
    a: Micros | None = Micros(ask)
    if not lo <= bid <= hi or f.fair < BAND_LO:
        b = None
        dropped.append("bid")
    if not lo <= ask <= hi or f.fair > BAND_HI:
        a = None
        dropped.append("ask")
    return _Sides(b, a, tuple(dropped))


def _active_event(v: MarketView, p: Policy) -> ScheduledEvent | None:
    """Ticket 20: the scheduled event whose window holds `now` for this market (both ends inside), or None. With
    several, the widest. A pure function of the view and the Policy."""
    mid = str(v.market.market)
    hit = [e for e in p.scheduled_events if mid in e.markets and e.at - e.before <= v.now <= e.at + e.after]
    return max(hit, key=lambda e: e.widen, default=None)


def _widened(base: _Sides, wide: _Sides) -> _Sides:
    """The wide quote, kept one-way: a side the base quote does not have stays absent; a side never moves in."""
    bid = None if base.bid is None or wide.bid is None else Micros(min(base.bid, wide.bid))
    ask = None if base.ask is None or wide.ask is None else Micros(max(base.ask, wide.ask))
    return _Sides(bid, ask, tuple(dict.fromkeys((*base.band_dropped, *wide.band_dropped))))


def _tag_event(d: Decision, e: ScheduledEvent) -> Decision:
    # first in the text: the record cuts the tail of `why`, never the event label
    return dataclasses.replace(d, event=e.name, reason=f'event "{e.name}" +{_c(e.widen)}; {d.reason}')


def quote_prices(f: FairPrice, delta: Prob, q: Usd, p: Policy, tick: Micros) -> QuotePair | None:
    """The Quote around F (no book check): one side or two, or None when both leave the tick band."""
    s = _band_sides(f, delta, q, p, tick)
    if s.bid is None and s.ask is None:
        return None
    return QuotePair(bid=s.bid, ask=s.ask, size=p.unit_usd)


def needs_reprice(
    own: OwnOrder, new_price: Micros, f_now: Prob, delta: Prob, p: Policy, tick: Micros, outward: bool = False
) -> bool:
    """R66: the rounded price moves by at least reprice_min_ticks ticks AND (|dF| > delta/2, or F moved toward
    our order by at least reprice_toward_min). `new_price` is the new YES price of that side. Compared in
    whole micros, so no float edge decides."""
    old = yes_price(own.side, own.price)
    if abs(new_price - old) < p.reprice_min_ticks * tick:
        return False
    if outward and (new_price < old if own.side == "BUY_YES" else new_price > old):
        return True  # ticket 20: inside an event window a live order moves out to the wider price, never in
    d_f = round(f_now * MICROS_PER_UNIT) - round(own.fair_at_quote * MICROS_PER_UNIT)
    if 2 * abs(d_f) > round(delta * MICROS_PER_UNIT):
        return True
    toward = -d_f if own.side == "BUY_YES" else d_f  # F falling toward our bid, rising toward our ask
    return toward >= round(p.reprice_toward_min * MICROS_PER_UNIT)


# --- take slot (R64, R65) -------------------------------------------------------------------


def _staleness(v: MarketView, o: BookOrder, first_seen: datetime, gap: float, p: Policy) -> StalenessProof:
    """Age from the UUIDv7 id when it parses, else from our first sight. F at first seen comes only from
    our own history; an order older than that history is `unknown_seen_before_start` (E5), never proven."""
    f = v.fair
    assert f is not None
    born = uuid7_time(o.intent, v.now)
    src: Literal["uuid7", "first_seen"] = "uuid7" if born is not None else "first_seen"
    order_t = born if born is not None else first_seen
    age = v.now - order_t
    hist = v.fair_history
    since = hist.since(v.market.market) if hist is not None else None
    ff: Prob | None = None
    if since is not None and order_t >= since:
        past = hist.at(v.market.market, first_seen) if hist is not None else None
        ff = past.fair if past is not None else None
    yp = yes_price(o.side, o.price) / MICROS_PER_UNIT
    result: Literal["proven", "not_proven", "unknown_seen_before_start"]
    if ff is None:
        result = "unknown_seen_before_start"
    else:
        # the order was on the right side of F when first seen, and F has moved past it since
        moved = (ff >= yp > f.fair) if o.side == "BUY_YES" else (ff <= yp < f.fair)
        result = "proven" if moved and age >= p.take_min_order_age else "not_proven"
    return StalenessProof(
        first_seen=first_seen,
        age_source=src,
        age=max(age, timedelta(0)),
        fair_at_first_seen=ff,
        fair_now=f.fair,
        order_price=o.price,
        result=result,
        size_x_gap_usd=size_x_gap(o, gap),
    )


def _mapping_recheck(identity: Sequence[IdentityResult], p: Policy) -> tuple[str, str | None]:
    """R65: classify() again on the cached reads in the MarketView. No LLM call."""
    changed: list[str] = []
    n = 0
    for r in identity:
        if r.match not in _USABLE or r.venue_read is None or r.ref_read is None:
            continue
        n += 1
        cls, why = classify(r.venue_read, r.ref_read, p.max_gap_h)
        if cls != r.match:
            changed.append(why[0] if why else cls.value)
    if changed:
        return f"mapping recheck: {len(changed)} of {n} reads changed class", changed[0]
    return f"mapping recheck: {n} cached reads, class unchanged", None


def decide_take(v: MarketView, p: Policy) -> Decision | None:
    """The take-slot Decision for one market, or None. Candidate: edge - u > take_edge_minus_u. Always a
    Hold here: venue_seed (Seed account, R64), take_path_off (proven stale, Take path off, R65) or
    check_mapping (a big gap without a staleness proof, R65)."""
    f = v.fair
    if f is None or refuse_code(v.identity) is not None:
        return None
    u = u_at_age(f, (v.now - f.at).total_seconds(), p)
    best: tuple[int, float, str, Decision] | None = None
    for o, first_seen in v.foreign:
        yp = yes_price(o.side, o.price) / MICROS_PER_UNIT
        gap = yp - f.fair if o.side == "BUY_YES" else f.fair - yp  # how far the order is on our good side
        if gap - u <= p.take_edge_minus_u:
            continue
        sp = _staleness(v, o, first_seen, gap, p)
        our_side: Side = "BUY_NO" if o.side == "BUY_YES" else "BUY_YES"
        our_price = Micros(MICROS_PER_UNIT - o.price)  # BUY_NO at 1 - bid, or BUY_YES at 1 - (NO price)
        take = TakeOrder(target=o.intent, side=our_side, price=our_price,
                         size=Usd(min(take_cost(o, our_side, our_price), p.unit_usd)), staleness=sp)
        clause: str | None = None
        if o.owner in v.seed_accounts:
            rank, code = 0, VENUE_SEED
            why = f"Seed order {_mc(yes_price(o.side, o.price))} vs F {_c(f.fair)}: never taken"
        elif sp.result == "proven":
            rank, code = 2, TAKE_PATH_OFF
            why = f"stale order {_mc(yes_price(o.side, o.price))} vs F {_c(f.fair)}: Take path off"
        else:
            rank, code = 1, CHECK_MAPPING
            why, clause = _mapping_recheck(v.identity, p)
        why = f"{why}; gap {_c(gap)} u {_c(u)}; size x gap USD {sp.size_x_gap_usd:.2f}"
        d = _decision(v, DecisionKind.HOLD, code, why, f, u, None, None, clause=clause, take=take)
        key = (rank, sp.size_x_gap_usd, str(o.intent))
        if best is None or key[:2] > best[:2] or (key[:2] == best[:2] and key[2] < best[2]):
            best = (*key, d)
    return best[3] if best is not None else None


# --- decide ---------------------------------------------------------------------------------


def _uses_price_model(identity: Sequence[IdentityResult]) -> bool:
    return any(r.match in _USABLE and r.ref is not None and r.ref.venue.startswith("price_model:")
               for r in identity)


def _hedge_line(v: MarketView, p: Policy) -> str | None:
    """R119 (spec 7.1): no hedge is built. HBAR and SAUCE (Price model) records say so."""
    if not _uses_price_model(v.identity):
        return None
    if abs(v.inventory) < p.hedge_min_usd:
        return f"Hedge: skipped, below minimum (USD {p.hedge_min_usd:g})"
    return "Hedge: skipped, no hedge venue"


def _match(identity: Sequence[IdentityResult]) -> MatchClass | None:
    classes = {r.match for r in identity if r.ref is not None}
    for c in (MatchClass.SAME, MatchClass.ADJUSTABLE, MatchClass.DIFFERENT):
        if c in classes:
            return c
    return identity[0].match if identity else None


def _rejected_clause(identity: Sequence[IdentityResult]) -> str | None:
    """The first Rejected reference's clause (R60): shown on the market's records."""
    for r in identity:
        if r.match == MatchClass.DIFFERENT and r.ref is not None and r.reasons:
            return r.reasons[0]
    return None


def _decision(
    v: MarketView,
    kind: DecisionKind,
    code: str,
    why: str,
    f: FairPrice | None,
    u: Prob | None,
    delta: Prob | None,
    quote: QuotePair | None,
    clause: str | None = None,
    take: TakeOrder | None = None,
    reprice_phase: Literal["cancel", "place"] | None = None,
) -> Decision:
    return Decision(
        market=v.market.market,
        kind=kind,
        code=code,
        reason=why,
        clause=clause if clause is not None else _rejected_clause(v.identity),
        match=_match(v.identity),
        fair=f.fair if f is not None else None,
        u=u,
        delta=delta,
        quote=quote,
        take=take,
        reprice_id=v.reprice_id if reprice_phase is not None else None,
        reprice_phase=reprice_phase,
    )


def _with_hedge(d: Decision, hedge: str | None) -> Decision:
    if hedge is None:
        return d
    room = WHY_MAX_BYTES - encoded_len(hedge) - 2  # the record caps `why` on its encoded form (M2)
    return dataclasses.replace(d, reason=f"{cut_encoded(d.reason, room)}; {hedge}")


def _cross_holds(
    v: MarketView, sides: _Sides, f: FairPrice, u: Prob, delta: Prob
) -> tuple[Micros | None, Micros | None, list[Decision]]:
    """R10 in decide: a side that would cross or touch a foreign resting order (YES prices) becomes its own
    Hold `would_cross`; the other side stays (scene 4). The executor checks the book again before send."""
    bids = [yes_price(o.side, o.price) for o, _ in v.foreign if o.side == "BUY_YES"]
    asks = [yes_price(o.side, o.price) for o, _ in v.foreign if o.side == "BUY_NO"]
    bid, ask = sides.bid, sides.ask
    holds: list[Decision] = []
    if bid is not None and asks and bid >= min(asks):
        holds.append(_decision(v, DecisionKind.HOLD, WOULD_CROSS,
                               f"bid {_mc(bid)} would cross resting ask {_mc(min(asks))}", f, u, delta, None))
        bid = None
    if ask is not None and bids and ask <= max(bids):
        holds.append(_decision(v, DecisionKind.HOLD, WOULD_CROSS,
                               f"ask {_mc(ask)} would cross resting bid {_mc(max(bids))}", f, u, delta, None))
        ask = None
    return bid, ask, holds


def _quote_why(f: FairPrice, u: Prob, delta: Prob, q: QuotePair, band: tuple[str, ...]) -> str:
    sides = " ".join(f"{n} {_mc(x)}" for n, x in (("bid", q.bid), ("ask", q.ask)) if x is not None)
    why = f"F {_c(f.fair)} u {_c(u)} delta {_c(delta)}; {sides}"
    if band:
        why += f"; {'/'.join(band)} outside tick band"
    return why


def _main(
    v: MarketView, p: Policy, f: FairPrice, u: Prob, delta: Prob, q: QuotePair | None, sides: _Sides,
    crossed: bool, wait: tuple[str, ...] = (), event: ScheduledEvent | None = None,
) -> Decision | None:
    """Quote, Reprice or Hold for the market's own orders (R23, R66)."""
    live = [o for o in v.own if o.state in LIVE_STATES]
    if v.repricing == "cancel_pending":
        return _decision(v, DecisionKind.HOLD, REPRICING, "Reprice: waiting for the cancel", f, u, delta, None)
    if any(o.state == OrderState.PENDING_CANCEL for o in v.own):  # R23: no place while any cancel is pending
        return _decision(v, DecisionKind.HOLD, CANCEL_PENDING, "a cancel is pending on this market", f, u, delta,
                         None)
    if v.repricing != "ready" and live:
        # H1 (R66, R12, R10): live orders first. A side with no legal new price (band, would_cross) or a moved
        # price is cancelled (Reprice cancel phase); the place phase follows only if a legal price exists then.
        tick = v.market.tick
        for o in live:
            name = "bid" if o.side == "BUY_YES" else "ask"
            new = None if q is None else (q.bid if o.side == "BUY_YES" else q.ask)
            if new is None or needs_reprice(o, new, f.fair, delta, p, tick, outward=event is not None):
                tag = min(x.intent for x in live)  # R23: the lowest IntentId tags every cancelled order
                old = _mc(yes_price(o.side, o.price))
                if new is None:
                    cause = ("outside the tick band" if name in sides.band_dropped
                             else "resume wait" if name in wait else "would cross")
                    moved = f"{name} {old}: no legal price at F {_c(f.fair)} ({cause}); cancel only"
                else:
                    moved = f"F {_c(o.fair_at_quote)} -> {_c(f.fair)}; {old} -> {_mc(new)}"
                return dataclasses.replace(
                    _decision(v, DecisionKind.REPRICE, "reprice_cancel", moved, f, u, delta, None),
                    reprice_id=tag, reprice_phase="cancel",
                )
    if q is None:
        if wait and not sides.band_dropped and not crossed:
            return _decision(v, DecisionKind.HOLD, RESUME_WAIT,
                             f"{'/'.join(wait)} resume wait: {p.stale_resume_ticks} quotable ticks after a cancel", f,
                             u, delta, None)
        if crossed and not sides.band_dropped:
            return None  # the would_cross Hold(s) are this market's record
        return _decision(v, DecisionKind.HOLD, OUTSIDE_TICK_BAND,
                         f"F {_c(f.fair)}: no quote side inside the tick band", f, u, delta, None)
    why = _quote_why(f, u, delta, q, sides.band_dropped)
    if wait:
        why += f"; {'/'.join(wait)} resume wait"
    if v.repricing == "ready":
        return _decision(v, DecisionKind.REPRICE, "reprice_place", why, f, u, delta, q, reprice_phase="place")
    if not live:
        return _decision(v, DecisionKind.QUOTE, "quote", why, f, u, delta, q)
    # a side with no live order (dropped earlier by would_cross or the band) comes back when legal
    live_sides = {o.side for o in live}
    bid = q.bid if "BUY_YES" not in live_sides else None
    ask = q.ask if "BUY_NO" not in live_sides else None
    if bid is not None or ask is not None:
        add = QuotePair(bid=bid, ask=ask, size=q.size)
        return _decision(v, DecisionKind.QUOTE, "quote", _quote_why(f, u, delta, add, sides.band_dropped), f, u,
                         delta, add)
    return _decision(v, DecisionKind.HOLD, RESTING, f"quote rests; {why}", f, u, delta, None)


class MercatrixStrategy:
    """The real strategy: pure over (MarketView, Policy)."""

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        hedge = _hedge_line(v, p)
        out, bid, ask = _decide(v, p)
        return [_finish(v, d, hedge) for d in _exit_step(v, out, bid, ask)]


def _exit_step(v: MarketView, out: list[Decision], bid: Micros | None, ask: Micros | None) -> list[Decision]:
    """R134: the ONE exit step, run after every path of _decide (its early returns give no legal side). A live
    order (not already PENDING_CANCEL, R134 b) on a side with no legal quote now is cancelled: the market's Refuse
    or Hold carries the cancel (one decision, one record, R134 d), else a Hold `live_order_cancel` does. Pure: it
    never raises on a stuck cancel (R134 c; the ledger's cancel_not_working path owns resends)."""
    cancelable = [o for o in v.own if o.state in LIVE_STATES and o.state != OrderState.PENDING_CANCEL]
    legal = {"BUY_YES": bid is not None, "BUY_NO": ask is not None}
    exposed = [o for o in cancelable if not legal[o.side]]
    if not exposed or any(d.reprice_phase == "cancel" for d in out):
        return out
    tag = min(o.intent for o in cancelable)  # R23: the lowest IntentId tags every cancelled order
    for i in range(len(out) - 1, -1, -1):
        d = out[i]
        if d.kind in (DecisionKind.REFUSE, DecisionKind.HOLD) and d.take is None and d.reprice_phase is None:
            out[i] = dataclasses.replace(d, reprice_id=tag, reprice_phase="cancel")  # _finish names the cancels
            return out
    hold = _decision(v, DecisionKind.HOLD, LIVE_ORDER_CANCEL, "no legal quote for a live order", v.fair, None,
                     None, None)
    return [*out, dataclasses.replace(hold, reprice_id=tag, reprice_phase="cancel")]


def _finish(v: MarketView, d: Decision, hedge: str | None) -> Decision:
    """The last step of decide(): the hedge line, and for a cancel-phase decision the names of the cancelled
    orders (F3)."""
    if d.reprice_phase != "cancel":
        return _with_hedge(d, hedge)
    # F3 (gate 09): the executor cancels EVERY live order of the market not already PENDING_CANCEL (cancel_all_ids;
    # R134 b), also on a legal side, so the record names each of them
    sent = sorted((o for o in v.own if o.state in LIVE_STATES and o.state != OrderState.PENDING_CANCEL),
                  key=lambda o: o.intent)
    names = [f"{'bid' if o.side == 'BUY_YES' else 'ask'} {_mc(yes_price(o.side, o.price))}" for o in sent]
    return dataclasses.replace(d, reason=_cancel_why(names, d.reason, hedge))


def _cancel_why(names: Sequence[str], reason: str, hedge: str | None) -> str:
    """A `why` within WHY_MAX_BYTES on its encoded form: "cancelled <names>; <reason, cut>; <hedge>". The names come
    first and are never cut. What gives way, in order: the reason, then the hedge line, then names: only when the
    names alone do not fit does the why name what fits in IntentId order and end with "+N more" (N = the orders not
    named). No silent drop."""
    full = "cancelled " + ", ".join(names)
    tail = f"; {hedge}" if hedge else ""
    if encoded_len(full) + encoded_len(tail) > WHY_MAX_BYTES:
        tail = ""  # the hedge goes before any name (gate 10 F3)
    fixed = encoded_len(full) + encoded_len(tail)
    if fixed <= WHY_MAX_BYTES:
        room = WHY_MAX_BYTES - fixed - 2  # "; " before the reason
        body = cut_encoded(reason, room) if room > 0 else None
        return full + (f"; {body}" if body else "") + tail
    for k in range(len(names) - 1, -1, -1):
        why = "cancelled " + ", ".join([*names[:k], f"+{len(names) - k} more"])
        if encoded_len(why) <= WHY_MAX_BYTES:
            return why
    return f"cancelled +{len(names)} more"  # not reached: k = 0 always fits


def _is_fed(v: MarketView) -> bool:
    """R135: the Fed market is known by its Polymarket FED_SLUG or Kalshi H0 reference, not by a Prism id."""
    fed = {("polymarket", FED_SLUG), ("kalshi", KALSHI_FED_H0)}
    return any(r.match in _USABLE and r.ref is not None and (r.ref.venue, r.ref.market) in fed for r in v.identity)


def _resumed(v: MarketView, p: Policy, side: Side) -> bool:
    """R134(a): a side cancelled by R134 comes back only after stale_resume_ticks quotable ticks in a row."""
    n = v.side_resume.get(side)
    return n is None or n >= p.stale_resume_ticks


def _decide(v: MarketView, p: Policy) -> tuple[list[Decision], Micros | None, Micros | None]:
    """The market's decisions and the legal (bid, ask) at this tick. Every early return gives (None, None)."""
    code = refuse_code(v.identity)
    if code is not None:
        clause = _rejected_clause(v.identity) or code
        return [_decision(v, DecisionKind.REFUSE, code, f"no usable reference: {code}", None, None, None, None,
                          clause=clause)], None, None
    if _is_fed(v):
        # R135: which Prism Fed outcome is YES is not proven [H] until its statement is read (ticket 13 Verify)
        return [_decision(v, DecisionKind.HOLD, FED_SIDE_UNPROVEN,
                          "Fed: which outcome is YES is not proven yet; no quote", None, None, None, None)], None, None
    f = v.fair
    if f is None or not all(map(math.isfinite, (f.fair, f.u, f.sigma_f))):
        # no finite F: nothing to price from (controller ruling; a NaN is never clipped to a price)
        return [_decision(v, DecisionKind.REFUSE, NO_USABLE_REFERENCE, "no finite fair price from the references",
                          None, None, None, None, clause=NO_USABLE_REFERENCE)], None, None
    usable = {r.ref for r in v.identity if r.match in _USABLE and r.ref is not None}
    if not f.sources or not set(f.sources) <= usable:
        # R60: F built from a reference that is not usable now (Rejected since) adds nothing either
        return [_decision(v, DecisionKind.HOLD, NO_FAIR, "F came from a reference not usable now", None, None,
                          None, None)], None, None
    u = u_at_age(f, (v.now - f.at).total_seconds(), p)
    fa = dataclasses.replace(f, u=u)
    out: list[Decision] = []
    take = decide_take(v, p)
    if take is not None:
        out.append(take)
    tick = v.market.tick
    if tick <= 0 or MICROS_PER_UNIT % tick != 0:
        out.append(_decision(v, DecisionKind.HOLD, BAD_TICK, f"venue tick {tick} is not a legal grid", f, u, None,
                             None))
        return out, None, None
    ev = _active_event(v, p)
    base = _band_sides(fa, half_spread(fa, p, Prob(0.0)), v.inventory, p, tick)
    delta = half_spread(fa, p, ev.widen if ev is not None else Prob(0.0))
    sides = base if ev is None else _widened(base, _band_sides(fa, delta, v.inventory, p, tick))
    bid, ask, holds = _cross_holds(v, base, f, u, delta)  # the base quote decides what may be placed at all
    bid = bid if bid is None else sides.bid
    ask = ask if ask is None else sides.ask
    out += holds
    wait: list[str] = []
    if bid is not None and not _resumed(v, p, "BUY_YES"):
        bid, wait = None, [*wait, "bid"]
    if ask is not None and not _resumed(v, p, "BUY_NO"):
        ask, wait = None, [*wait, "ask"]
    q = QuotePair(bid=bid, ask=ask, size=p.unit_usd) if bid is not None or ask is not None else None
    main = _main(v, p, fa, u, delta, q, sides, bool(holds), tuple(wait), ev)
    if main is not None:
        out.append(main if ev is None else _tag_event(main, ev))
    return out, bid, ask


def make_strategy(p: Policy) -> Strategy:
    return MercatrixStrategy()
