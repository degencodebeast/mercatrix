"""OrderLedger: own orders, their states, fills and inventory (R14-R24, R106). Lane 1, ticket 2.

Sole writer of own orders. Every change that has a Store event kind appends that event FIRST, then changes
memory (R17, R19): a failed write leaves the ledger as it was. Orders do not survive a restart (cancel-all at
start, R27); fills do, so a new ledger folds fills, inventory and entry price from the Store.

The repricing state is never stored (R23, H1, H2): view() derives it from the reprice tags on the OwnOrders.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    LIVE_STATES,
    MICROS_PER_UNIT,
    Book,
    BookOrder,
    FillEvent,
    IntentId,
    LedgerView,
    MarketId,
    Micros,
    OrderState,
    OwnOrder,
    Portfolio,
    Prob,
    RepriceState,
    Side,
    SubmitResult,
    Usd,
)
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.store import Store

EPS = 1e-9  # USD sizes come from the venue as decimals; compare with a tolerance far below one Micro

# R15 (Q1): status ranks. An update to a lower rank is stale and is rejected. Two exceptions, both explicit:
# a cancel REJECTED by the API (PENDING_CANCEL -> OPEN/PARTIAL) and a fill (any live state -> FILLED).
RANK: dict[OrderState, int] = {
    OrderState.PENDING_CREATE: 0,
    OrderState.UNKNOWN_SUBMIT: 0,
    OrderState.OPEN: 1,
    OrderState.PARTIAL: 2,
    OrderState.PENDING_CANCEL: 3,
    OrderState.CANCELED: 4,
    OrderState.FILLED: 4,
    OrderState.FAILED: 4,
}
FINISHED = frozenset({OrderState.CANCELED, OrderState.FILLED, OrderState.FAILED})
GONE_FOR_REPRICE = frozenset({OrderState.CANCELED, OrderState.FILLED})  # R23 (H2): both count as gone

RepriceOutcome = Literal["placed", "gate_drop", "would_cross", "hold", "send_failed"]


class PlaceRefused(ValueError):
    """before_send refused: the intent id was used before (R24, never retried blind), or the market has an
    order in PENDING_CANCEL (R23, no new place while a cancel is pending)."""


def _micro(x: float) -> int:
    return round(x * MICROS_PER_UNIT)


def fill_id(intent: IntentId, cumulative_filled: float) -> str:
    """R19 (Q4): the stable fill id when Prism gives none: sha256(IntentId, cumulative filled), the filled
    size in whole micro-USD so float noise cannot make two ids for one fill."""
    return hashlib.sha256(f"{intent}:{_micro(cumulative_filled)}".encode()).hexdigest()


def yes_price(side: Side, price: Micros) -> Prob:
    """YES-equivalent price: a BUY_NO at p is a sell of YES at 1 - p."""
    return Prob((price if side == "BUY_YES" else MICROS_PER_UNIT - price) / MICROS_PER_UNIT)


def signed_size(side: Side, size: float) -> float:
    """Signed YES-equivalent USD: BUY_YES adds, BUY_NO (short YES) subtracts."""
    return size if side == "BUY_YES" else -size


def next_entry(q: float, entry: float | None, dq: float, x: float) -> tuple[float, float | None]:
    """R21 (Q9): new (position, entry) after a signed fill dq at YES price x. Add on the same side ->
    size-weighted average; reduce -> keep entry; flip -> the fill price; flat -> no entry."""
    q_new = q + dq
    if abs(q_new) <= EPS:
        return 0.0, None
    if abs(q) <= EPS or entry is None:
        return q_new, x
    if q * dq > 0:
        return q_new, (abs(q) * entry + abs(dq) * x) / (abs(q) + abs(dq))
    if abs(dq) < abs(q):
        return q_new, entry
    return q_new, x


def _fill_data(f: FillEvent) -> dict[str, object]:
    return {
        "fill_id": f.fill_id, "intent": f.intent, "market": f.market, "side": f.side,
        "shares_usd": f.shares_usd, "price": f.price, "fee_usd": f.fee_usd,
    }


def _num(v: object) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise TypeError("fill event holds a non-number")
    return float(v)


def _fill_from(d: dict[str, object]) -> FillEvent:
    side: Side = "BUY_YES" if d["side"] == "BUY_YES" else "BUY_NO"
    return FillEvent(
        fill_id=str(d["fill_id"]), intent=IntentId(str(d["intent"])), market=MarketId(str(d["market"])),
        side=side, shares_usd=Usd(_num(d["shares_usd"])), price=Micros(int(_num(d["price"]))),
        fee_usd=Usd(_num(d["fee_usd"])),
    )


def _ms(later: datetime, earlier: datetime | None) -> int | None:
    return None if earlier is None else round((later - earlier).total_seconds() * 1000)


class OrderLedger:
    def __init__(self, policy: Policy, store: Store) -> None:
        self.policy = policy
        self.store = store
        self._orders: dict[IntentId, OwnOrder] = {}  # every order of this run, finished ones too (R15)
        self._fills: dict[str, FillEvent] = {}  # by fill id, in Store order (R19)
        self._inv: dict[MarketId, float] = {}
        self._entry: dict[MarketId, float | None] = {}
        self._book_at: dict[MarketId, datetime] = {}  # read time of the last book applied per market (R18)
        self.reconciled_through: datetime | None = None  # R19 complete-through mark: last full good read
        for e in store.events("fill"):
            self._fold(_fill_from(e.data))

    # --- reads --------------------------------------------------------------------------------

    def order(self, intent: IntentId) -> OwnOrder:
        return self._orders[intent]

    def view(self) -> LedgerView:
        """Live orders plus finished orders that still carry a reprice tag (the derivation needs them)."""
        orders = tuple(o for o in self._orders.values() if o.state in LIVE_STATES or o.reprice_tag is not None)
        inventory = {m: Usd(q) for m, q in self._inv.items() if q != 0.0}
        return LedgerView(orders=orders, inventory=inventory, repricing=self._repricing())

    def _repricing(self) -> dict[MarketId, tuple[RepriceState, IntentId]]:
        """R23 (H1, H2), derived each call: `cancel_pending` while ANY tagged order of the market is
        PENDING_CANCEL; `ready` when every tagged order is gone (CANCELED or FILLED); else `none` (absent).
        A market with no tagged order is never in the dict."""
        tagged: dict[MarketId, list[OwnOrder]] = {}
        for o in self._orders.values():
            if o.reprice_tag is not None:
                tagged.setdefault(o.market, []).append(o)
        out: dict[MarketId, tuple[RepriceState, IntentId]] = {}
        for m, os_ in tagged.items():
            tag = min(o.reprice_tag for o in os_ if o.reprice_tag is not None)
            if any(o.state == OrderState.PENDING_CANCEL for o in os_):
                out[m] = ("cancel_pending", tag)
            elif all(o.state in GONE_FOR_REPRICE for o in os_):
                out[m] = ("ready", tag)
        return out

    def fills(self) -> Sequence[FillEvent]:
        """Deduped by fill id (R19)."""
        return tuple(self._fills.values())

    def entry_price(self, market: MarketId) -> Prob | None:
        """R21: YES-equivalent entry price of the market position; None when flat."""
        e = self._entry.get(market)
        return None if e is None else Prob(e)

    def cancel_all_ids(self, market: MarketId | None = None) -> list[IntentId]:
        """R20 (Q5): cancel-all = cancel each known live id, explicitly. No wildcard cancel exists."""
        return sorted(
            o.intent for o in self._orders.values()
            if o.state in LIVE_STATES and (market is None or o.market == market)
        )

    # --- place and cancel (record before send, R17) -------------------------------------------

    def before_send(
        self,
        intent: IntentId,
        market: MarketId,
        side: Side,
        price: Micros,
        size: Usd,
        fair: Prob,
        now: datetime,
        reprice_id: IntentId | None = None,
    ) -> None:
        """Appends order_create_pending, then holds the order as PENDING_CREATE. A place with a reprice id
        ends that market's Reprice (E7): its tags are dropped."""
        if intent in self._orders:
            raise PlaceRefused(f"intent {intent} was sent before (R24: never retried blind)")
        if any(o.market == market and o.state == OrderState.PENDING_CANCEL for o in self._orders.values()):
            raise PlaceRefused(f"market {market} has an order in PENDING_CANCEL (R23)")
        self.store.append(StoreEvent("order_create_pending", now, {
            "intent": intent, "market": market, "side": side, "price": price, "size": size, "fair": fair,
            "rid": reprice_id,
        }))
        self._orders[intent] = OwnOrder(
            intent=intent, tx=None, market=market, side=side, price=price, size=size, filled=Usd(0.0),
            state=OrderState.PENDING_CREATE, missed_reads=0, created_at=now, ack_at=None, cancel_sent_at=None,
            gone_at=None, fair_at_quote=fair, reprice_tag=None, cancel_sends=0,
        )
        if reprice_id is not None:
            self._drop_tags(market, reprice_id)

    def on_submit(self, intent: IntentId, r: SubmitResult, now: datetime) -> None:
        """ACCEPTED -> OPEN; REJECTED -> FAILED (the only way to FAILED, R18); UNKNOWN -> UNKNOWN_SUBMIT (R24).
        The ack latency is measured from the local send time (R17)."""
        o = self._orders[intent]
        self.store.append(StoreEvent("order_ack", now, {
            "intent": intent, "status": r.status, "tx": r.tx, "latency_ms": _ms(now, o.created_at),
        }))
        early = o.state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT)
        if r.status == "ACCEPTED":
            state = OrderState.OPEN if early else o.state  # a read may have moved it on already
            self._set(o, state=state, ack_at=now, tx=r.tx if r.tx is not None else o.tx)
        elif r.status == "REJECTED" and early:
            self._set(o, state=OrderState.FAILED, gone_at=now)
        elif r.status == "UNKNOWN" and o.state == OrderState.PENDING_CREATE:
            self._set(o, state=OrderState.UNKNOWN_SUBMIT)

    def before_cancel(self, intent: IntentId, now: datetime, reprice_tag: IntentId | None = None) -> None:
        """Appends order_cancel_pending (with the reprice tag as `rid`), then PENDING_CANCEL. A cancel is by
        explicit id (R20). An order already in PENDING_CANCEL is left alone: resends are R106."""
        o = self._orders[intent]
        if o.state in FINISHED:
            raise ValueError(f"order {intent} is finished ({o.state}); nothing to cancel")
        if o.state == OrderState.PENDING_CANCEL:
            return
        self.store.append(StoreEvent("order_cancel_pending", now, {
            "intent": intent, "market": o.market, "rid": reprice_tag,
        }))
        self._set(o, state=OrderState.PENDING_CANCEL, cancel_sent_at=now, cancel_sends=0, missed_reads=0,
                  reprice_tag=reprice_tag)

    def on_cancel_result(self, intent: IntentId, r: SubmitResult, now: datetime) -> MarketId | None:
        """A cancel ack is not final (R23): ACCEPTED or UNKNOWN keeps PENDING_CANCEL. Only an explicit API
        REJECTED reopens the order (R15), without its reprice tag. Returns the market when that left it with no
        tagged order, so the agent logs Hold `reprice_cancel_rejected` (F2)."""
        o = self._orders[intent]
        self.store.append(StoreEvent("order_cancel_result", now, {
            "intent": intent, "status": r.status, "latency_ms": _ms(now, o.cancel_sent_at),
        }))
        if r.status != "REJECTED" or o.state != OrderState.PENDING_CANCEL:
            return None
        had_tag = o.reprice_tag is not None
        self._set(o, state=OrderState.PARTIAL if o.filled > EPS else OrderState.OPEN, reprice_tag=None,
                  cancel_sent_at=None, cancel_sends=0, missed_reads=0)
        if had_tag and not any(x.market == o.market and x.reprice_tag is not None for x in self._orders.values()):
            return o.market
        return None

    # --- cancel resends (R106, H3) ------------------------------------------------------------

    def due_resends(self, now: datetime) -> list[IntentId]:
        """PENDING_CANCEL orders whose last cancel send is at least cancel_resend_after_s old and that have
        resends left. Pure: the resend itself is on_resend."""
        return sorted(
            o.intent for o in self._orders.values()
            if o.state == OrderState.PENDING_CANCEL
            and o.cancel_sent_at is not None
            and (now - o.cancel_sent_at).total_seconds() >= self.policy.cancel_resend_after_s
            and o.cancel_sends < self.policy.cancel_resend_max
        )

    def on_resend(self, intent: IntentId, now: datetime) -> bool:
        """Before a resend: appends order_cancel_resend, moves cancel_sent_at to now, counts the send. Returns
        True (records nothing, send nothing) when the order already used all cancel_resend_max resends."""
        o = self._orders[intent]
        if o.state != OrderState.PENDING_CANCEL:
            return False
        if o.cancel_sends >= self.policy.cancel_resend_max:
            return True
        n = o.cancel_sends + 1
        self.store.append(StoreEvent("order_cancel_resend", now, {"intent": intent, "n": n}))
        self._set(o, cancel_sent_at=now, cancel_sends=n)
        return False

    # --- reprice tags (R23, F2) ---------------------------------------------------------------

    def reprice_finished(self, market: MarketId, reprice_id: IntentId, outcome: RepriceOutcome, now: datetime) -> None:
        """Whatever happened to the place phase (placed, gate drop, would_cross, Hold, send failed), the market's
        tags for this Reprice are dropped, so the next view() reads `none`."""
        self._drop_tags(market, reprice_id)

    def _drop_tags(self, market: MarketId, reprice_id: IntentId) -> None:
        for o in list(self._orders.values()):
            if o.market == market and o.reprice_tag == reprice_id and o.state in FINISHED:
                self._set(o, reprice_tag=None)

    # --- reconcile (R15, R16, R18, R22, R24) --------------------------------------------------

    def reconcile(self, books: dict[MarketId, Book], portfolio: Portfolio, now: datetime) -> list[str]:
        """Apply one good read. Snapshot first: every own order the books show is updated before any miss is
        counted. A book whose read time is not newer than the last applied one for its market is the same
        snapshot again and changes nothing (R18). A market absent from `books` was not read: no miss (R22).
        Returns mismatch problems; the agent HALTs on any (never a market Pull)."""
        fresh = {m: b for m, b in books.items() if m not in self._book_at or b.read_at > self._book_at[m]}
        shown: dict[IntentId, tuple[MarketId, BookOrder]] = {}
        for m, b in books.items():
            for x in b.orders:
                shown[x.intent] = (m, x)
        listed = {x.intent for x in portfolio.open_intents}
        problems: list[str] = []
        missing: list[OwnOrder] = []
        for o in list(self._orders.values()):
            hit = shown.get(o.intent)
            if hit is not None and (hit[0] in fresh or o.market in fresh):
                m, x = hit
                if m != o.market or x.side != o.side or x.price != o.price or abs(x.size - o.size) > EPS:
                    problems.append(f"identity_conflict {o.intent}: ours {o.market} {o.side} {o.price} {o.size}, "
                                    f"venue {m} {x.side} {x.price} {x.size}")
                elif o.state in FINISHED:
                    if o.state != OrderState.FILLED:
                        problems.append(f"finished order {o.intent} ({o.state}) is in the book again")
                else:
                    self._seen(o, x, now)
            elif hit is None and o.market in fresh and o.state in LIVE_STATES and o.intent not in listed:
                missing.append(o)
        for o in missing:
            self._missed(self._orders[o.intent], now)
        for m, b in fresh.items():
            self._book_at[m] = b.read_at
        self.reconciled_through = now
        return problems

    def on_read_failed(self) -> None:
        """R22 (Q11): a failed read is not a missed read. No miss count, no state and no mark changes."""
        return

    def _seen(self, o: OwnOrder, x: BookOrder, now: datetime) -> None:
        if x.filled > o.filled + EPS:  # filled size never decreases (R15): a lower value is stale
            self._book_fill(o, x.filled, now)
            o = self._orders[o.intent]
            if o.state in FINISHED:
                return
        state = o.state
        if state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT, OrderState.OPEN):
            state = OrderState.PARTIAL if o.filled > EPS else OrderState.OPEN
        self._set(o, state=state, missed_reads=0)  # PENDING_CANCEL stays while the book shows it (R15)

    def _missed(self, o: OwnOrder, now: datetime) -> None:
        if o.state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT):
            if (now - o.created_at).total_seconds() < self.policy.pending_lookup_after_s:
                return  # R18: look a missing pending order up only after pending_lookup_after_s
            self._set(o, missed_reads=o.missed_reads + 1)  # never FAILED by a read (R18, R24)
        elif o.state == OrderState.PENDING_CANCEL:
            n = o.missed_reads + 1
            if n >= self.policy.gone_after_missed_reads:
                self._set(o, state=OrderState.CANCELED, missed_reads=n, gone_at=now)
            else:
                self._set(o, missed_reads=n)
        else:
            self._set(o, missed_reads=o.missed_reads + 1)

    # --- fills (R19, R21) ---------------------------------------------------------------------

    def on_fill(self, f: FillEvent, now: datetime) -> bool:
        """A fill from any source (book diff, portfolio, executor). Deduped by fill id; stored before memory
        changes. Returns False for a fill already counted."""
        if f.fill_id in self._fills:
            return False
        self.store.append(StoreEvent("fill", now, _fill_data(f)))
        self._fold(f)
        o = self._orders.get(f.intent)
        if o is not None and o.state not in FINISHED:
            filled = o.filled + f.shares_usd
            if filled >= o.size - EPS:
                self._set(o, filled=Usd(o.size), state=OrderState.FILLED, gone_at=now)
            else:
                state = OrderState.PARTIAL if o.state in (OrderState.OPEN,) else o.state
                self._set(o, filled=Usd(filled), state=state)
        return True

    def _book_fill(self, o: OwnOrder, cumulative: float, now: datetime) -> None:
        """A book read shows more filled size than we hold: the difference is one fill, id from the cumulative
        filled size. A fill another source already counted has raised o.filled, so it is not counted twice."""
        f = FillEvent(fill_id(o.intent, cumulative), o.intent, o.market, o.side, Usd(cumulative - o.filled),
                      o.price, Usd(0.0))
        if not self.on_fill(f, now):
            self._set(self._orders[o.intent], filled=Usd(max(o.filled, cumulative)))

    def _fold(self, f: FillEvent) -> None:
        self._fills[f.fill_id] = f
        q, e = next_entry(self._inv.get(f.market, 0.0), self._entry.get(f.market),
                          signed_size(f.side, f.shares_usd), yes_price(f.side, f.price))
        self._inv[f.market] = q
        self._entry[f.market] = e

    # --- one writer of OwnOrder -----------------------------------------------------------------

    def _set(self, o: OwnOrder, **changes: object) -> None:
        self._orders[o.intent] = dataclasses.replace(o, **changes)  # type: ignore[arg-type]


def make_ledger(p: Policy, store: Store) -> OrderLedger:
    return OrderLedger(p, store)
