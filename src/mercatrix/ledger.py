"""OrderLedger: own orders, their states, fills and inventory (R14-R24, R106, R128). Lane 1, ticket 2.

Sole writer of own orders. Every change that has a Store event kind appends that event FIRST, then changes
memory (R17, R19): a failed write leaves the ledger as it was. Orders do not survive a restart (cancel-all at
start, R27); fills do, so a new ledger folds fills, inventory and entry price from the Store.

The repricing state is never stored (R23, H1, H2): view() derives it from the reprice tags on the OwnOrders.
"""

from __future__ import annotations

import dataclasses
import hashlib
import typing
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    LIVE_STATES,
    MICROS_PER_UNIT,
    Book,
    BookOrder,
    CauseTag,
    FillEvent,
    IntentId,
    LedgerView,
    MarketId,
    Micros,
    OrderState,
    OwnOrder,
    Portfolio,
    PrismKey,
    Prob,
    RepriceState,
    Shares,
    Side,
    SubmitResult,
    TxId,
    Usd,
    exposure_usd,
    yes_price_of,
)
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.store import Store

ACK_REASON_MAX = 300  # chars of a not-accepted reason kept in `order_ack` (ticket 35)
SHARE_TOL = 1  # R128: the venue rounds positions to whole micro-shares; sizes are exact integers (R129)

# R15 (Q1): status ranks PENDING_CREATE = UNKNOWN_SUBMIT < OPEN < PARTIAL < PENDING_CANCEL < finished. The
# transitions below never move an order to a lower rank, with two explicit exceptions: a cancel REJECTED by the
# API (PENDING_CANCEL -> OPEN/PARTIAL) and a fill (any live state -> FILLED). Guard tests: tests/test_ledger_guards.py.
FINISHED = frozenset({OrderState.CANCELED, OrderState.FILLED, OrderState.FAILED})
GONE_FOR_REPRICE = frozenset({OrderState.CANCELED, OrderState.FILLED})  # R23 (H2): both count as gone

# R23 (Q-02-4): every end of a Reprice place phase. The agent reports one per `ready` market per tick.
RepriceOutcome = Literal["placed", "gate_drop", "would_cross", "hold", "stopped", "partial", "error"]

Problem = tuple[CauseTag, str]

# R18 (Q-02-1): the agent halts once per tick; the cause is the highest-ranked problem, not the first listed.
HALT_RANK: tuple[CauseTag, ...] = ("unknown_submit", "cancel_not_working", "reconcile_mismatch")


def halt_cause(problems: Sequence[Problem]) -> CauseTag:
    """The one HALT cause for a tick's reconcile problems, by HALT_RANK."""
    causes = {c for c, _ in problems}
    for c in HALT_RANK:
        if c in causes:
            return c
    raise ValueError("halt_cause needs at least one problem")


def halt_detail(problems: Sequence[Problem]) -> str:
    """Every problem, for the `state` record detail."""
    return "; ".join(f"{c}: {d}" for c, d in problems)


def position_key(market: MarketId, side: Side) -> PrismKey:
    """R128: the position an order grows when it fills. BUY_YES grows `yes`; BUY_NO (our ask) grows `no`."""
    return PrismKey(market, "YES" if side == "BUY_YES" else "NO")


class PlaceRefused(ValueError):
    """before_send refused: the intent id was used before (R24, never retried blind), or the market has an
    order in PENDING_CANCEL (R23, no new place while a cancel is pending)."""


class IntentReused(PlaceRefused):
    """R16: the intent id is already in the Store or this run (any state): one id for two orders. Nothing is
    recorded or sent, and the next reconcile returns a reconcile_mismatch problem, so the agent HALTs."""


def fill_id(intent: IntentId, cumulative_filled: Shares) -> str:
    """R19 (Q4), R128: the stable fill id when Prism gives none: sha256(IntentId, cumulative filled
    micro-shares). A second read or a restart makes the same id for the same fill."""
    return hashlib.sha256(f"{intent}:{int(cumulative_filled)}".encode()).hexdigest()


def yes_price(side: Side, price: Micros) -> Prob:
    """YES-equivalent price: a BUY_NO at p is a sell of YES at 1 - p."""
    return Prob(yes_price_of(side, price) / MICROS_PER_UNIT)


def signed_size(side: Side, shares: int) -> int:
    """Signed YES-equivalent micro-shares: BUY_YES adds, BUY_NO (short YES) subtracts."""
    return shares if side == "BUY_YES" else -shares


def net_usd(q: int, entry: float | None) -> Usd:
    """The USD cost of a net position of q YES-equivalent micro-shares at its entry (R129, via exposure_usd):
    long YES pays the entry, short YES (held NO) pays 1 - entry. Signed like q."""
    if q == 0 or entry is None:
        return Usd(0.0)
    yes = Micros(min(max(round(entry * MICROS_PER_UNIT), 1), MICROS_PER_UNIT - 1))
    if q > 0:
        return exposure_usd(Shares(q), "BUY_YES", yes)
    return Usd(-exposure_usd(Shares(-q), "BUY_NO", yes))


def next_entry(q: int, entry: float | None, dq: int, x: float) -> tuple[int, float | None]:
    """R21 (Q9): new (position, entry) after a signed fill dq (micro-shares) at YES price x. Add on the same
    side -> share-weighted average; reduce -> keep entry; flip -> the fill price; flat -> no entry."""
    q_new = q + dq
    if q_new == 0:
        return 0, None
    if q == 0 or entry is None:
        return q_new, x
    if q * dq > 0:
        return q_new, (abs(q) * entry + abs(dq) * x) / (abs(q) + abs(dq))
    if abs(dq) < abs(q):
        return q_new, entry
    return q_new, x


def _fill_data(f: FillEvent) -> dict[str, object]:
    return {
        "fill_id": f.fill_id, "intent": f.intent, "market": f.market, "side": f.side,
        "shares": f.shares, "price": f.price, "fee_usd": f.fee_usd,
    }


def _num(v: object) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise TypeError("fill event holds a non-number")
    return float(v)


def _int(v: object) -> int:
    if not isinstance(v, int) or isinstance(v, bool):
        raise TypeError("fill event holds a non-integer size or price")
    return v


def _fill_from(d: dict[str, object]) -> FillEvent:
    side: Side = "BUY_YES" if d["side"] == "BUY_YES" else "BUY_NO"
    return FillEvent(
        fill_id=str(d["fill_id"]), intent=IntentId(str(d["intent"])), market=MarketId(str(d["market"])),
        side=side, shares=Shares(_int(d["shares"])), price=Micros(_int(d["price"])),
        fee_usd=Usd(_num(d["fee_usd"])),
    )


def _ms(later: datetime, earlier: datetime | None) -> int | None:
    return None if earlier is None else round((later - earlier).total_seconds() * 1000)


EXPIRY_SLACK_S = 30.0  # a vanish up to this long before the signed deadline still counts as the deadline (clock and read lag)


class OrderLedger:
    def __init__(self, policy: Policy, store: Store, order_ttl_s: float | None = None) -> None:
        self.policy = policy
        self.store = store
        # Ticket 39: the lifetime the order wire signs into each order (LIVE: Prism removes the order at its deadline).
        # None (PAPER, tests): orders do not expire. The deadline is created_at + this, also after a restart rebuild.
        self.order_ttl_s = order_ttl_s
        self._expired: list[IntentId] = []  # orders that ended at their deadline, drained by the agent for a line
        self._orders: dict[IntentId, OwnOrder] = {}  # every order of this run, finished ones too (R15)
        self._fills: dict[str, FillEvent] = {}  # by fill id, in Store order (R19)
        self._inv: dict[MarketId, int] = {}  # net YES-equivalent micro-shares
        self._entry: dict[MarketId, float | None] = {}
        self._book_at: dict[MarketId, datetime] = {}  # read time of the last book applied per market (R18)
        self.reconciled_through: datetime | None = None  # R19 complete-through mark: last full good read
        self._pos: dict[PrismKey, int] = {}  # R128: positions (micro-shares) from the last good portfolio read
        self._counted: dict[PrismKey, int] = {}  # R128: fill micro-shares counted per position key, all time
        # R128 pool, per key: unattributed growth = position - counted fills - stored offset - absorbed. All of it
        # is rebuilt from the Store on a restart: fills (claims are fills), the offset (one event, written at the
        # account's first-ever good read) and the HALT absorptions. Only the position comes from the venue.
        self._offset: dict[PrismKey, int] | None = None
        self._absorbed: dict[PrismKey, int] = {}
        self._blind: set[IntentId] = set()  # F2: placed before the account's first-ever good read, never shown
        self._cancel_first: dict[IntentId, datetime] = {}  # R128 F3: first cancel send, for the R23 assertion
        self._reported: set[tuple[CauseTag, IntentId]] = set()  # each problem is reported once
        self._missing_now: set[IntentId] = set()  # live orders not shown in the read being applied
        self._used: set[IntentId] = set()  # every intent id ever sent (Store create events): never sent again (R24)
        self._queued: list[Problem] = []  # problems found outside a read (R16 reuse), returned by the next reconcile
        self._rebuild()

    def _rebuild(self) -> None:
        """Rebuild from the Store: fills, the R128 offset and absorptions, and the orders still open in the Store
        (a create event with no order_final), so growth while the agent was down is attributed to them (R128)."""
        st = self.store
        for e in st.events("fill"):
            self._fold(_fill_from(e.data))
        for e in st.events("position_offset"):
            if self._offset is None:  # written once; the first one wins
                rows = e.data["offsets"]
                assert isinstance(rows, list)
                self._offset = {PrismKey(MarketId(str(m)), "YES" if o == "YES" else "NO"): int(v) for m, o, v in rows}
        for e in st.events("pool_absorb"):
            k = PrismKey(MarketId(str(e.data["market"])), "YES" if e.data["outcome"] == "YES" else "NO")
            self._absorbed[k] = self._absorbed.get(k, 0) + _int(e.data["shares"])
        final = {str(e.data["intent"]) for e in st.events("order_final")}
        acks: dict[str, str] = {str(e.data["intent"]): str(e.data["status"]) for e in st.events("order_ack")}
        txs: dict[str, object] = {str(e.data["intent"]): e.data.get("tx") for e in st.events("order_ack")}
        cancels: dict[str, list[datetime]] = {}
        for e in st.events("order_cancel_pending"):
            cancels.setdefault(str(e.data["intent"]), []).append(e.at)
        rejected: dict[str, int] = {}
        for e in st.events("order_cancel_result"):
            if e.data["status"] == "REJECTED":
                rejected[str(e.data["intent"])] = rejected.get(str(e.data["intent"]), 0) + 1
        resends: dict[str, list[datetime]] = {}
        for e in st.events("order_cancel_resend"):
            resends.setdefault(str(e.data["intent"]), []).append(e.at)
        filled: dict[str, int] = {}
        for f in self._fills.values():
            filled[f.intent] = filled.get(f.intent, 0) + f.shares
        for e in st.events("order_create_pending"):
            d = e.data
            i = IntentId(str(d["intent"]))
            self._used.add(i)
            if i in final or acks.get(i) == "REJECTED":
                continue
            side: Side = "BUY_YES" if d["side"] == "BUY_YES" else "BUY_NO"
            size = _int(d["size"])
            got = min(filled.get(i, 0), size)
            pending = len(cancels.get(i, [])) > rejected.get(i, 0)
            if pending:
                last = max(cancels[i])
                later = [t for t in resends.get(i, []) if t >= last]
                state, sent_at, sends = OrderState.PENDING_CANCEL, max([last, *later]), len(later)
                self._cancel_first[i] = last
            else:
                state, sent_at, sends = (OrderState.UNKNOWN_SUBMIT if acks.get(i) in (None, "UNKNOWN")
                                         else OrderState.PARTIAL if got else OrderState.OPEN), None, 0
            tx = txs.get(i)
            if got >= size:  # a crash between the last fill and its order_final: finish it now, never live
                state = OrderState.FILLED
            self._orders[i] = OwnOrder(
                intent=i, tx=TxId(str(tx)) if tx is not None else None, market=MarketId(str(d["market"])), side=side,
                price=Micros(_int(d["price"])), size=Shares(size), filled=Shares(got), state=state, missed_reads=0,
                created_at=e.at, ack_at=None, cancel_sent_at=sent_at, gone_at=None,
                fair_at_quote=Prob(_num(d["fair"])), reprice_tag=None, cancel_sends=sends,
            )
            if state == OrderState.FILLED:
                self.store.append(StoreEvent("order_final", e.at, {"intent": i, "state": state.value,
                                                                  "filled": size}))
                continue
            if self._offset is None:
                self._blind.add(i)

    # --- reads --------------------------------------------------------------------------------

    def order(self, intent: IntentId) -> OwnOrder:
        return self._orders[intent]

    def view(self) -> LedgerView:
        """Live orders plus finished orders that still carry a reprice tag (the derivation needs them)."""
        orders = tuple(o for o in self._orders.values() if o.state in LIVE_STATES or o.reprice_tag is not None)
        inventory = {m: net_usd(q, self._entry.get(m)) for m, q in self._inv.items() if q != 0}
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

    def position(self, market: MarketId) -> Shares:
        """Net YES-equivalent micro-shares from the counted fills: BUY_YES adds, BUY_NO subtracts (R129)."""
        return Shares(self._inv.get(market, 0))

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
        size: Shares,
        fair: Prob,
        now: datetime,
        reprice_id: IntentId | None = None,
    ) -> None:
        """Appends order_create_pending, then holds the order as PENDING_CREATE. A place with a reprice id
        ends that market's Reprice (E7): its tags are dropped."""
        if intent in self._orders or intent in self._used:
            self._report(self._queued, "reconcile_mismatch", intent,
                         f"intent {intent} is already in the Store: one id, two orders (R16); not sent")
            raise IntentReused(f"intent {intent} was sent before (R16, R24: never sent twice)")
        if any(o.market == market and o.state == OrderState.PENDING_CANCEL for o in self._orders.values()):
            raise PlaceRefused(f"market {market} has an order in PENDING_CANCEL (R23)")
        self.store.append(StoreEvent("order_create_pending", now, {
            "intent": intent, "market": market, "side": side, "price": price, "size": size, "fair": fair,
            "rid": reprice_id,
        }))
        self._used.add(intent)
        self._orders[intent] = OwnOrder(
            intent=intent, tx=None, market=market, side=side, price=price, size=size, filled=Shares(0),
            state=OrderState.PENDING_CREATE, missed_reads=0, created_at=now, ack_at=None, cancel_sent_at=None,
            gone_at=None, fair_at_quote=fair, reprice_tag=None, cancel_sends=0,
        )
        if self._offset is None:
            self._blind.add(intent)
        if reprice_id is not None:
            self._drop_tags(market, reprice_id)

    def on_submit(self, intent: IntentId, r: SubmitResult, now: datetime) -> None:
        """ACCEPTED -> OPEN; REJECTED -> FAILED (the only way to FAILED, R18); UNKNOWN -> UNKNOWN_SUBMIT (R24).
        The ack latency is measured from the local send time (R17)."""
        o = self._orders[intent]
        ack: dict[str, object] = {
            "intent": intent, "status": r.status, "tx": r.tx, "latency_ms": _ms(now, o.created_at),
        }
        if r.reason and r.status != "ACCEPTED":  # ticket 35: why the venue (or we) did not accept; already scrubbed
            ack["reason"] = r.reason[:ACK_REASON_MAX]
        self.store.append(StoreEvent("order_ack", now, ack))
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
        self._cancel_first[intent] = now  # this cancel's first send (resends do not pass here)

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
        self._cancel_first.pop(intent, None)  # the cancel ended: R23's window closes with it
        self._set(o, state=OrderState.PARTIAL if o.filled > 0 else OrderState.OPEN, reprice_tag=None,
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
        """Whatever happened to the place phase (RepriceOutcome), the market's tags for this Reprice are dropped,
        so the next view() reads `none` (F2, Q-02-4). The agent calls it in the same tick."""
        if outcome not in typing.get_args(RepriceOutcome):
            raise ValueError(f"unknown reprice outcome {outcome!r}")
        self._drop_tags(market, reprice_id)

    def _drop_tags(self, market: MarketId, reprice_id: IntentId) -> None:
        for o in list(self._orders.values()):
            if o.market == market and o.reprice_tag == reprice_id and o.state in FINISHED:
                self._set(o, reprice_tag=None)

    # --- reconcile (R15, R16, R18, R22, R24) --------------------------------------------------

    def reconcile(self, books: dict[MarketId, Book], portfolio: Portfolio, now: datetime) -> list[Problem]:
        """Apply one good read. Snapshot first: every own order the books show is updated before any miss is
        counted. A book whose read time is not newer than the last applied one for its market is the same
        snapshot again and changes nothing (R18). A market absent from `books` was not read: no miss (R22).
        An open intent of the portfolio counts as shown (its fills come from shares_filled, R128); when the book
        and the portfolio both show an order, its filled amount is the max of the two (F1).
        Returns (cause, detail) problems; the agent HALTs once on any, cause by HALT_RANK (never a market Pull).
        A problem about one order is reported once."""
        fresh = {m: b for m, b in books.items() if m not in self._book_at or b.read_at > self._book_at[m]}
        shown: dict[IntentId, tuple[MarketId, BookOrder]] = {}
        for m, b in books.items():
            for x in b.orders:
                shown[x.intent] = (m, x)
        listed = {x.intent: x for x in portfolio.open_intents}
        self._pos = dict(portfolio.positions)
        problems: list[Problem] = self._queued
        self._queued = []
        missing: list[OwnOrder] = []
        seen: list[IntentId] = []
        for o in list(self._orders.values()):
            hit = shown.get(o.intent)
            p = listed.get(o.intent)
            if hit is None and p is not None:
                hit = (o.market, p)
            elif hit is not None and p is not None and p.filled > hit[1].filled:  # F1: a lagging book loses
                hit = (hit[0], dataclasses.replace(hit[1], filled=p.filled))
            if hit is not None and (hit[0] in fresh or o.market in fresh):
                m, x = hit
                if m != o.market or x.side != o.side or x.price != o.price or x.size != o.size:
                    self._report(problems, "reconcile_mismatch", o.intent,
                                 f"identity conflict {o.intent}: ours {o.market} {o.side} {o.price} {o.size}, "
                                 f"venue {m} {x.side} {x.price} {x.size}")
                elif o.state in FINISHED:
                    if o.state != OrderState.FILLED:
                        self._report(problems, "reconcile_mismatch", o.intent,
                                     f"finished order {o.intent} ({o.state}) is in the book again")
                else:
                    self._seen(o, x, now, problems)
                    seen.append(o.intent)
            elif hit is None and o.market in fresh and o.state in LIVE_STATES:
                missing.append(o)
        if self._offset is None:  # the account's first-ever good read, after its shares_filled fills
            self._write_offset(now)
        self._missing_now = {o.intent for o in missing}
        gone: dict[PrismKey, list[OwnOrder]] = {}
        for o in missing:
            if self._missed(self._orders[o.intent], now, problems):
                gone.setdefault(position_key(o.market, o.side), []).append(self._orders[o.intent])
        flagged: set[PrismKey] = set()
        for key, orders in gone.items():
            before = len(problems)
            self._infer(key, orders, now, problems)
            if len(problems) > before:
                flagged.add(key)
        self._check_pools(set(fresh), flagged, now, problems)
        self._blind -= set(seen)  # shown: its fills come from shares_filled from here on
        for m, b in fresh.items():
            self._book_at[m] = b.read_at
        self.reconciled_through = now
        return problems

    def on_read_failed(self) -> None:
        """R22 (Q11): a failed read is not a missed read. No miss count, no state and no mark changes."""
        return

    def _report(self, problems: list[Problem], cause: CauseTag, intent: IntentId, detail: str) -> None:
        if (cause, intent) not in self._reported:
            self._reported.add((cause, intent))
            problems.append((cause, detail))

    def _seen(self, o: OwnOrder, x: BookOrder, now: datetime, problems: list[Problem]) -> None:
        if x.filled > o.filled:  # filled size never decreases (R15): a lower value is stale
            self._book_fill(o, x.filled, now)
            o = self._orders[o.intent]
            if o.state in FINISHED:
                return
        state = o.state
        if state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT, OrderState.OPEN):
            state = OrderState.PARTIAL if o.filled > 0 else OrderState.OPEN
        self._set(o, state=state, missed_reads=0)  # PENDING_CANCEL stays while the book shows it (R15)
        if (
            state == OrderState.PENDING_CANCEL
            and o.cancel_sends >= self.policy.cancel_resend_max
            and o.cancel_sent_at is not None
            and (now - o.cancel_sent_at).total_seconds() >= self.policy.cancel_resend_after_s
        ):  # R106 (H3): a 4th resend is due and the order is still on the book
            self._report(problems, "cancel_not_working", o.intent,
                         f"{o.intent} still in the book after {o.cancel_sends} cancel resends")

    def _missed(self, o: OwnOrder, now: datetime, problems: list[Problem]) -> bool:
        """Counts one missed read. Returns True when an OPEN, PARTIAL or PENDING_CANCEL order is now gone (missed
        gone_after_missed_reads good reads); R128 then decides what it means."""
        n = o.missed_reads + 1
        if o.state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT):
            if (now - o.created_at).total_seconds() < self.policy.pending_lookup_after_s:
                return False  # R18: look a missing pending order up only after pending_lookup_after_s
            self._set(o, missed_reads=n)  # never FAILED by a read (R18, R24)
            if n >= self.policy.gone_after_missed_reads:
                self._report(problems, "unknown_submit", o.intent,
                             f"{o.intent} ({o.state}) not seen in {n} good reads")
            return False
        self._set(o, missed_reads=n)  # OPEN, PARTIAL or PENDING_CANCEL: R128 decides at the gone read
        return n >= self.policy.gone_after_missed_reads

    def _is_missing(self, x: OwnOrder) -> bool:
        """Missing for R128: not shown in this read (even inside the pending lookup delay) or missed before."""
        return x.intent in self._missing_now or x.missed_reads > 0

    def _write_offset(self, now: datetime) -> None:
        """R128: the one offset event: position - counted fills per key at the account's first-ever good read."""
        keys = set(self._pos) | set(self._counted)
        rows = sorted([k.market, k.outcome, self._pos.get(k, 0) - self._counted.get(k, 0)] for k in keys)
        rows = [r for r in rows if r[2] != 0]
        self.store.append(StoreEvent("position_offset", now, {"offsets": rows}))
        self._offset = {PrismKey(MarketId(str(m)), "YES" if o == "YES" else "NO"): int(v) for m, o, v in rows}

    def _unattributed(self, key: PrismKey) -> int:
        """R128: position growth on the key that no counted fill explains (micro-shares; negative = shrank)."""
        offset = (self._offset or {}).get(key, 0) + self._absorbed.get(key, 0)
        return self._pos.get(key, 0) - self._counted.get(key, 0) - offset

    def _absorb(self, key: PrismKey, now: datetime) -> None:
        """A HALT keeps growth it could not attribute away from any later order on the key (a Store event)."""
        amount = self._unattributed(key)
        if amount:
            self.store.append(StoreEvent("pool_absorb", now, {"market": key.market, "outcome": key.outcome,
                                                              "shares": amount}))
            self._absorbed[key] = self._absorbed.get(key, 0) + amount

    def _check_pools(self, fresh: set[MarketId], flagged: set[PrismKey], now: datetime,
                     problems: list[Problem]) -> None:
        """R128, every good read, for the keys of the markets read: a pool below zero (the position shrank under
        what counted fills explain) -> HALT; growth with no missing order on the key to explain it (an outside
        trade, or growth since the last run with no open order of that run) -> HALT. Both are absorbed."""
        keys = set(self._pos) | set(self._counted) | set(self._offset or {}) | set(self._absorbed)
        for key in sorted((k for k in keys if k.market in fresh and k not in flagged),
                          key=lambda k: (k.market, k.outcome)):
            u = self._unattributed(key)
            if u < -SHARE_TOL:
                problems.append(("reconcile_mismatch", (f"{key.market} {key.outcome} position shrank {-u} "
                                                        "micro-shares below the counted fills")))
                self._absorb(key, now)
            elif u > SHARE_TOL and not any(
                x.state in LIVE_STATES and self._is_missing(x) and position_key(x.market, x.side) == key
                for x in self._orders.values()
            ):
                problems.append(("reconcile_mismatch", (f"{key.market} {key.outcome} position grew {u} "
                                                        "micro-shares with no order to explain it")))
                self._absorb(key, now)

    def _expired_at_deadline(self, o: OwnOrder, now: datetime) -> bool:
        """Ticket 39: no cancel sent, a known baseline, and the read is at or after the signed deadline (less slack)."""
        return (self.order_ttl_s is not None and o.state != OrderState.PENDING_CANCEL and o.intent not in self._blind
                and (now - o.created_at).total_seconds() >= self.order_ttl_s - EXPIRY_SLACK_S)

    def take_expired(self) -> list[IntentId]:
        """Orders that ended at their deadline since the last call (drained once)."""
        out, self._expired = self._expired, []
        return out

    def _placed_during_cancel(self, o: OwnOrder) -> bool:
        """R23, asserted where R128 relies on it: no order of the market was placed after o's first cancel."""
        first = self._cancel_first.get(o.intent)
        return first is not None and any(
            x.market == o.market and x.intent != o.intent and x.created_at > first for x in self._orders.values()
        )

    def _infer(self, key: PrismKey, orders: list[OwnOrder], now: datetime, problems: list[Problem]) -> None:
        """R128: orders gone from the book and the open intents (OPEN, PARTIAL, or PENDING_CANCEL, F3). Growth is
        the key's unattributed growth: our position on the side the order buys beyond every counted fill.
        - Unknown baseline (placed before the first good read, never shown, F2) or a broken R23: HALT, no fill.
        - Two or more gone on one key in one window: HALT, no fill, unless all were PENDING_CANCEL with no growth.
        - Growth while another order on the key is missing (its fill may be unseen): HALT, no fill; the growth
          stays for that order.
        - Growth over the remainder: fill the remainder, HALT (the excess is absorbed).
        - Growth = remainder (within rounding): inferred fill at the limit price, FILLED.
        - Less growth: inferred fill for the growth (if any), then CANCELED. For an order with no cancel sent that
          is a HALT; for a PENDING_CANCEL order it is the normal fill-then-cancel case.
        A HALT absorbs growth it did not attribute, so no later order on the key can claim it."""
        growth = self._unattributed(key)
        if growth <= SHARE_TOL and all(self._expired_at_deadline(o, now) for o in orders):
            for o in orders:  # ticket 39: the venue removed them at their signed deadline; no fill, no problem
                self._set(o, state=OrderState.CANCELED, gone_at=now)
                self._expired.append(o.intent)
            return
        if len(orders) >= 2:
            for o in orders:
                self._set(o, state=OrderState.CANCELED, gone_at=now)
            if growth <= SHARE_TOL and all(o.state == OrderState.PENDING_CANCEL for o in orders):
                return
            self._absorb(key, now)
            ids = ", ".join(o.intent for o in orders)
            problems.append(("reconcile_mismatch", (f"orders {ids} on {key.market} {key.outcome} gone in one "
                                                    "window; position growth cannot be split")))
            return
        o = orders[0]
        rest = o.size - o.filled
        cancel_sent = o.state == OrderState.PENDING_CANCEL
        problem: str | None = None
        absorb = True
        if o.intent in self._blind:
            problem = f"{o.intent} gone with an unknown baseline (no good portfolio read before it went missing)"
        elif cancel_sent and self._placed_during_cancel(o):
            problem = f"{o.intent} gone; an order of {o.market} was placed during its cancel (R23)"
        elif growth > SHARE_TOL and any(x.intent != o.intent and x.state in LIVE_STATES and self._is_missing(x)
                                        and position_key(x.market, x.side) == key for x in self._orders.values()):
            # another order on the key is missing: its fill may be in the growth, unseen. No attribution; the
            # growth stays for that order to claim when it goes.
            problem = f"{o.intent} gone while another order on {key.market} {key.outcome} is missing; growth " \
                      f"{growth} cannot be attributed"
            absorb = False
        elif growth > rest + SHARE_TOL:
            self._infer_fill(o, rest, now)
            problem = f"{o.intent} gone; {key.outcome} position grew {growth}, over its {rest} micro-shares open"
        elif growth >= rest - SHARE_TOL:
            self._infer_fill(o, rest, now)
            self._finish_full(o.intent, now)
            return
        else:
            if growth > SHARE_TOL:
                self._infer_fill(o, growth, now)
            if not cancel_sent:
                problem = (f"{o.intent} gone with {rest} micro-shares open, {key.outcome} position grew "
                           f"{max(growth, 0)}")
        if self._orders[o.intent].state not in FINISHED:
            self._set(self._orders[o.intent], state=OrderState.CANCELED, gone_at=now)
        if problem is not None:
            if absorb:
                self._absorb(key, now)
            problems.append(("reconcile_mismatch", problem))

    def _finish_full(self, intent: IntentId, now: datetime) -> None:
        """An order whose filled amount reached its size is FILLED even when the last fill was a duplicate (the crash
        state between a fill and its order_final, gate 02 R2-F1)."""
        o = self._orders[intent]
        if o.state not in FINISHED and o.filled >= o.size:
            self._set(o, state=OrderState.FILLED, gone_at=now)

    def _infer_fill(self, o: OwnOrder, size: int, now: datetime) -> None:
        """The inferred fill uses the order's limit price; its id comes from the cumulative filled size, so a
        second read or a restart never counts it twice (R128)."""
        cum = Shares(o.filled + size)
        self.on_fill(FillEvent(fill_id(o.intent, cum), o.intent, o.market, o.side, Shares(size), o.price, Usd(0.0)),
                     now)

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
            filled = o.filled + f.shares
            if filled >= o.size:
                self._set(o, filled=Shares(o.size), state=OrderState.FILLED, gone_at=now)
            else:
                state = OrderState.PARTIAL if o.state in (OrderState.OPEN,) else o.state
                self._set(o, filled=Shares(filled), state=state)
        return True

    def _book_fill(self, o: OwnOrder, cumulative: Shares, now: datetime) -> None:
        """A book read shows more filled size than we hold: the difference is one fill, id from the cumulative
        filled size. A fill another source already counted has raised o.filled, so it is not counted twice."""
        f = FillEvent(fill_id(o.intent, cumulative), o.intent, o.market, o.side, Shares(cumulative - o.filled),
                      o.price, Usd(0.0))
        if not self.on_fill(f, now):
            self._set(self._orders[o.intent], filled=Shares(max(o.filled, cumulative)))
            self._finish_full(o.intent, now)

    def _fold(self, f: FillEvent) -> None:
        self._fills[f.fill_id] = f
        key = position_key(f.market, f.side)
        self._counted[key] = self._counted.get(key, 0) + f.shares
        q, e = next_entry(self._inv.get(f.market, 0), self._entry.get(f.market),
                          signed_size(f.side, f.shares), yes_price(f.side, f.price))
        self._inv[f.market] = q
        self._entry[f.market] = e

    # --- one writer of OwnOrder -----------------------------------------------------------------

    def _set(self, o: OwnOrder, **changes: object) -> None:
        new = dataclasses.replace(o, **changes)  # type: ignore[arg-type]
        if new.state in FINISHED and o.state not in FINISHED:  # stored first: a restart must not reopen it
            self.store.append(StoreEvent("order_final", new.gone_at or new.created_at, {
                "intent": new.intent, "state": new.state.value, "filled": new.filled,
            }))
        self._orders[o.intent] = new


def make_ledger(p: Policy, store: Store, order_ttl_s: float | None = None) -> OrderLedger:
    return OrderLedger(p, store, order_ttl_s)
