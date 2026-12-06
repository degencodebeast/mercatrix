"""Executor: the ONLY importer of venue.prism_orders outside ops, kit and venue (R7). Turns approved Decisions into
orders. Lane 1, ticket 3; ticket 4a: the Store-built stop check (R40), block-then-sweep `stop` (R39), and the
cancel phase on any kind (a Refuse or Hold that carries R134 cancels, F1).

Before EACH maker send, in this order (R10, R11, R12, R13, R17, R40):
1. size checks for the whole Decision: USD size > 0 and >= the venue minimum (USD 1 [E MacroMetadata]);
2. per leg: price on the market tick (from the market cache, R26) or the whole Decision is refused; a price
   outside [tick, 1 - tick] drops that leg (`outside_tick_band`, never clamped); Shares > 0 after conversion
   (R129: `to_micro_shares` on the YES-equivalent price, side-aware);
3. the stop check; a fresh book read; `would_cross` on YES-equivalent prices (touching counts as crossing):
   a crossing leg is held (`would_cross`), the other leg may rest;
4. `ledger.before_send` (record before send, R17); IntentReused / PlaceRefused is a refusal, never a retry;
5. `place`; then `ledger.on_submit`.
Only `would_cross` and `outside_tick_band` allow a one-sided quote. Any other failure of a leg (reject, error,
unknown, stop, failed book read, ledger refusal) stops the pair and cancels the leg already placed (R13).
`as_sent(d)` returns the Decision as it went out (one-sided with its code, or a Hold), for the record.
"""

from __future__ import annotations

import dataclasses
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from mercatrix.domain import (
    MICROS_PER_UNIT,
    Book,
    CauseTag,
    Decision,
    DecisionKind,
    IntentId,
    MarketId,
    Micros,
    OrderState,
    Prob,
    QuotePair,
    Shares,
    Side,
    StateChange,
    SubmitResult,
    Usd,
    to_micro_shares,
    usd_micros,
    yes_price_of,
)
from mercatrix.ledger import PlaceRefused
from mercatrix.records import EV_FIELD_OVERHEAD, WHY_MAX_BYTES, cut_encoded, encoded_len
from mercatrix.risk import stop_pending
from mercatrix.venue.prism_orders import OrderNotSent, PrismOrders, is_pending_reason, scrub_reason

if TYPE_CHECKING:
    from mercatrix.ledger import OrderLedger
    from mercatrix.policy import Policy
    from mercatrix.risk import RiskGate
    from mercatrix.store import Store, StoreEvent
    from mercatrix.venue.prism_read import PrismRead

REGION_REJECT_MAX = 3  # ticket 36
_NOTE_MAX = 60  # chars of a cancel reason kept in the record `why`
_NOTE_MIN = 24  # bytes: a smaller room than this and the note is left out
MIN_ORDER_USD = Usd(1.0)  # Prism MacroMetadata.min_order_size_usd [E research 01]
ONE_SIDED_CODES = frozenset({"would_cross", "outside_tick_band"})  # R13: the only reasons a pair may go one-sided


def would_cross(side: Side, yes_price: Micros, book: Book) -> bool:
    """R10: a BUY_YES at YES price y crosses or touches any resting BUY_NO whose YES price is <= y; a BUY_NO (our
    ask at YES price y) crosses or touches any resting BUY_YES at >= y. Every order counts, ours too."""
    for o in book.orders:
        oy = yes_price_of(o.side, o.price)
        if side == "BUY_YES" and o.side == "BUY_NO" and oy <= yes_price:
            return True
        if side == "BUY_NO" and o.side == "BUY_YES" and oy >= yes_price:
            return True
    return False


@dataclass(frozen=True)
class _Leg:
    side: Side
    yes: Micros  # YES-equivalent price
    price: Micros  # paid for the side bought (BookOrder / OwnOrder convention)
    shares: Shares


class Executor:
    def __init__(
        self,
        orders: PrismOrders,
        read: PrismRead,
        ledger: OrderLedger,
        policy: Policy,
        stop_requested: Callable[[], bool],
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.orders = orders
        self.read = read
        self.ledger = ledger
        self.policy = policy
        self.stop_requested = stop_requested
        self.clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self.sleep: Callable[[float], None] = sleep or time.sleep
        self._sent: list[tuple[Decision, Decision]] = []  # (as decided, as sent) for as_sent()
        self._halts: list[tuple[CauseTag, str]] = []
        self._region_rejects = 0  # ticket 36: places in a row that Prism refused for the region (grpc-status 7)
        self._place_lines: list[str] = []  # ticket 35: one terminal line per REJECTED place, drained by the agent
        self._cancel_note: str | None = None  # the first unconfirmed cancel of this apply(): status and reason

    # --- decisions ----------------------------------------------------------------------------

    def apply(self, d: Decision) -> list[SubmitResult]:
        if d.kind == DecisionKind.QUOTE or (d.kind == DecisionKind.REPRICE and d.reprice_phase == "place"):
            return self._quote(d)
        if d.reprice_phase == "cancel":  # a Reprice cancel phase, or a Refuse/Hold carrying R134 cancels (F1)
            ids = self.ledger.cancel_all_ids(d.market)
            tag = d.reprice_id or (min(ids) if ids else None)
            self._cancel_note = None
            self._cancel(ids, tag)
            self._note_cancel(d)
            return []
        if d.kind == DecisionKind.PULL:
            self._cancel_note = None
            self.cancel_intents(self.ledger.cancel_all_ids(d.market))
            self._note_cancel(d)
            return []
        if d.kind == DecisionKind.TAKE:
            self._remember(d, _hold(d, "take_not_live"))  # below the cut line: no Take is sent (take_live off)
        return []

    def as_sent(self, d: Decision) -> Decision:
        """The Decision as it went out (for the record): unchanged when every leg was sent as decided."""
        for i, (orig, sent) in enumerate(self._sent):
            if orig is d:
                del self._sent[i]
                return sent
        return d

    def _note_cancel(self, d: Decision) -> None:
        """An unconfirmed cancel puts its status and reason in the record's `why`. In a cancel-phase `why`
        ("cancelled <names>; ...") the note goes AFTER the names, which are never cut, and is shortened to the room
        left; with no room it is left out. The encoder cuts `why` to its fixed budget (R6): the record never grows."""
        note, self._cancel_note = self._cancel_note, None
        if not note:
            return
        why_max = WHY_MAX_BYTES if d.event is None else WHY_MAX_BYTES - EV_FIELD_OVERHEAD - encoded_len(d.event)
        head, rest = "", d.reason
        if d.reason.startswith("cancelled "):
            head, _, rest = d.reason.partition("; ")
        room = why_max - (encoded_len(head) + 2 if head else 0)
        if room < _NOTE_MIN:
            return
        cut = cut_encoded(note, min(room, max(_NOTE_MIN, room // 2)) if head else room)  # after names: half is left
        text = "; ".join(x for x in (head, cut, rest) if x)
        self._remember(d, dataclasses.replace(d, reason=text))

    def _remember(self, d: Decision, sent: Decision) -> None:
        if sent != d:
            self._sent.append((d, sent))
            del self._sent[:-256]  # bounded: the agent reads each one in the same tick

    def _refuse(self, d: Decision, code: str) -> list[SubmitResult]:
        self._remember(d, _hold(d, code))
        return []

    def _tick(self, market: MarketId) -> Micros | None:
        cached = getattr(self.read, "tick", None)
        if callable(cached):
            t = cached(market)
            return Micros(t) if isinstance(t, int) else None
        for m in self.read.get_markets():
            if m.market == market:
                return m.tick
        return None

    def _quote(self, d: Decision) -> list[SubmitResult]:
        q = d.quote
        if q is None:
            return []
        if usd_micros(q.size) <= 0:
            return self._refuse(d, "non_positive_size")
        if usd_micros(q.size) < usd_micros(MIN_ORDER_USD):
            return self._refuse(d, "below_min_size")
        if self._halts:
            return self._refuse(d, "halt_pending")  # a HALT is queued this tick: no new order before it applies
        try:
            tick = self._tick(d.market)
        except Exception:  # noqa: BLE001 - no market metadata, no send
            tick = None
        if tick is None or tick <= 0:
            return self._refuse(d, "no_market_tick")
        held: dict[Side, str] = {}
        legs: list[_Leg] = []
        sides: tuple[tuple[Side, Micros | None], ...] = (("BUY_YES", q.bid), ("BUY_NO", q.ask))
        for side, yes in sides:
            if yes is None:
                continue
            if yes % tick != 0:
                return self._refuse(d, "off_tick")  # R11: never reaches the signer
            if not tick <= yes <= MICROS_PER_UNIT - tick:
                held[side] = "outside_tick_band"  # R12: rejected, never clamped
                continue
            shares = to_micro_shares(q.size, side, Micros(yes))
            if shares <= 0:
                return self._refuse(d, "non_positive_size")
            legs.append(_Leg(side, Micros(yes), yes_price_of(side, Micros(yes)), shares))

        results: list[SubmitResult] = []
        placed: list[tuple[Side, IntentId]] = []
        fail: str | None = None
        fair = d.fair
        in_flight: IntentId | None = None
        try:
            for leg in legs:
                if self.stop_requested():
                    fail = "stop_requested"
                    break
                try:
                    book = self.read.get_book(d.market)
                except Exception:  # noqa: BLE001 - no fresh book, no send (R10)
                    fail = "book_read_failed"
                    break
                if would_cross(leg.side, leg.yes, book):
                    held[leg.side] = "would_cross"
                    continue
                now = self.clock()
                intent = self.orders.new_intent_id(now)
                rid = d.reprice_id if d.kind == DecisionKind.REPRICE else None
                try:
                    self.ledger.before_send(intent, d.market, leg.side, leg.price, leg.shares,
                                            fair if fair is not None else Prob(leg.yes / MICROS_PER_UNIT), now, rid)
                except PlaceRefused:
                    fail = "ledger_refused"  # IntentReused included: a refusal, never a retry (R16, R24)
                    break
                in_flight = intent  # gate L-c: from the send on the order may rest, even if place() is interrupted
                r = self._place(intent, d.market, leg)
                self.ledger.on_submit(intent, r, self.clock())
                self._count_region_reject(r)
                if r.status == "REJECTED":
                    self._place_lines.append(
                        f"place REJECTED {str(d.market)[-8:]} {leg.side} {leg.yes / 10_000:g}c: "
                        f"{_printable(r.reason) or 'no reason given'}")
                results.append(r)
                if r.status != "ACCEPTED":
                    fail = "leg_rejected" if r.status == "REJECTED" else "leg_unknown"
                    break
                placed.append((leg.side, intent))
                in_flight = None
        except Exception as e:  # noqa: BLE001
            # R13 (gate M1, controller ruling): an error in any leg step cancels every placed leg, the record says
            # Hold `leg_error`, and the tick goes on. A cancel that fails or is unknown HALTs (no blind retry).
            self._cancel_or_halt([i for _, i in placed] + ([in_flight] if in_flight else []), type(e).__name__)
            self._remember(d, _hold(d, "leg_error"))
            return results
        except BaseException:  # KeyboardInterrupt, SystemExit: cancel, then stop
            self._cancel_or_halt([i for _, i in placed] + ([in_flight] if in_flight else []), "interrupted")
            raise
        if fail is not None and placed:
            # R13: the first leg never rests alone after a failure. Gate M-a: the same guard as the error path, so
            # a Store or venue error here queues a HALT and never escapes the tick.
            self._cancel_or_halt([i for _, i in placed], fail)
            placed = []
        self._remember(d, _as_sent(d, q, {s for s, _ in placed}, held, fail))
        return results

    def _count_region_reject(self, r: SubmitResult) -> None:
        """Ticket 36: grpc-status 7 with "region" in the message, REGION_REJECT_MAX times in a row (any other place
        result resets the count), queues one HALT `region_blocked` and one terminal line. The HALT blocks every
        later place; nothing is retried."""
        rs = r.reason or ""
        if not (r.status == "REJECTED" and re.search(r"grpc-status=7(?!\d)", rs) and "region" in rs.lower()):
            self._region_rejects = 0
            return
        self._region_rejects += 1
        if self._region_rejects == REGION_REJECT_MAX:
            text = (f"Prism refused {REGION_REJECT_MAX} orders in a row because it is not available in this region; "
                    "the agent is halted and sends no more orders until an operator restarts it")
            self._halts.append(("region_blocked", text))
            self._place_lines.append(f"HALTED: {text}")

    def _place(self, intent: IntentId, market: MarketId, leg: _Leg) -> SubmitResult:
        try:
            return self.orders.place(intent, market, leg.side, leg.price, leg.shares)
        except OrderNotSent as e:  # our own refusal: nothing was sent; keep its (scrubbed) text as the reason
            return SubmitResult(intent=intent, tx=None, status="REJECTED", reason=scrub_reason(str(e)))
        except Exception:  # noqa: BLE001 - the order may have left: unknown, never retried blind (R24)
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN")

    # --- cancels ------------------------------------------------------------------------------

    def _cancel_send(self, intent: IntentId, market: MarketId | None = None) -> SubmitResult:
        try:
            return self.orders.cancel(intent, market)
        except OrderNotSent:
            return SubmitResult(intent=intent, tx=None, status="REJECTED")
        except Exception:  # noqa: BLE001 - unknown result
            return SubmitResult(intent=intent, tx=None, status="UNKNOWN")

    def _cancel(self, intents: Sequence[IntentId], tag: IntentId | None) -> None:
        """Cancel by explicit id (R20), each recorded before it is sent (R17). Cancels are allowed in every
        Trading state, so the stop check does not block them."""
        for i in intents:
            try:
                o = self.ledger.order(i)
            except KeyError:
                continue
            if o.state not in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT, OrderState.OPEN,
                               OrderState.PARTIAL):
                continue  # finished, or already PENDING_CANCEL (resends are R106)
            self.ledger.before_cancel(i, self.clock(), tag)
            r = self._cancel_send(i, o.market)
            if r.reason and r.status != "ACCEPTED" and self._cancel_note is None:
                self._cancel_note = f"cancel {r.status}: {r.reason[:_NOTE_MAX]}"
            self.ledger.on_cancel_result(i, r, self.clock())

    def cancel_intents(self, intents: Sequence[IntentId]) -> None:
        self._cancel(intents, None)

    def _cancel_or_halt(self, intents: Sequence[IntentId], why: str) -> None:
        """Error path: cancel each id once; nothing is retried. Q-03-7, R15: a REJECTED cancel leaves the order in
        its prior state (the ledger reopens it to OPEN; the next tick may cancel again, reconcile sees a fill). Only
        an UNKNOWN result or an exception queues a HALT `reconcile_mismatch` (the agent applies it this tick)."""
        for i in intents:
            try:
                o = self.ledger.order(i)
                self.ledger.before_cancel(i, self.clock(), None)
                r = self._cancel_send(i, o.market)
                self.ledger.on_cancel_result(i, r, self.clock())
                known = r.status != "UNKNOWN" or is_pending_reason(r.reason)  # a wait for the mirror is no unknown outcome
                # ACCEPTED: pending cancel; REJECTED: back to OPEN (R15)
            except Exception:  # noqa: BLE001 - the cancel's outcome is not known
                known = False
            if not known:
                self._halts.append(("reconcile_mismatch",
                                    f"leg error ({why}): cancel of placed leg {i} raised or is unknown"))

    def poll_step2_waits(self) -> None:
        """Ticket 30: one non-blocking mirror check per order whose step 1 is done and whose step 2 waits. Step 2
        goes once the mirror shows the on-chain cancel; the order stays PENDING_CANCEL (exposure counted) until
        then. No ledger write for a check that finds nothing; never a sleep; never a second cancel (R134)."""
        waiting = getattr(self.orders, "awaiting_step2", None)
        if waiting is None:
            return
        now = self.clock()
        errors = getattr(self.orders, "mirror_errors", 0)
        for i in list(waiting()):
            if getattr(self.orders, "mirror_errors", 0) > errors:
                break  # the mirror timed out or refused the connection: the rest wait for the next tick
            try:
                o = self.ledger.order(i)
            except KeyError:
                self.orders.drop_wait(i)  # type: ignore[attr-defined]
                continue
            if o.state != OrderState.PENDING_CANCEL:
                self.orders.drop_wait(i)  # type: ignore[attr-defined]
                continue
            try:
                r = self.orders.finish_cancel(i, now)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - unknown result: the ledger keeps PENDING_CANCEL
                r = SubmitResult(intent=i, tx=None, status="UNKNOWN")
            if r is not None:
                self.ledger.on_cancel_result(i, r, self.clock())

    def take_place_lines(self) -> list[str]:
        """The terminal lines for REJECTED places since the last call (drained once)."""
        out, self._place_lines = self._place_lines, []
        return out

    def take_halts(self) -> list[tuple[CauseTag, str]]:
        """HALTs the executor asks for (drained once). The agent turns each into risk.halt and a `state` record."""
        out, self._halts = self._halts, []
        drain = getattr(self.orders, "take_halts", None)  # the order client's stops (ticket 30): one HALT each
        if drain is not None:
            out += [("reconcile_mismatch", detail) for _, detail in drain()]
        return out

    def resend_cancels(self, intents: Sequence[IntentId]) -> None:
        """R106: one resend per due PENDING_CANCEL order, recorded first; none past cancel_resend_max."""
        for i in intents:
            try:
                market = self.ledger.order(i).market
            except KeyError:
                continue  # not an order of this ledger: nothing to resend
            if self.ledger.on_resend(i, self.clock()):
                continue
            self.ledger.on_cancel_result(i, self._cancel_send(i, market), self.clock())

    def cancel_unknown(self, intent: IntentId, market: MarketId) -> SubmitResult:
        """Startup cancel-all of an order the ledger does not hold (a previous run's, R27): sent by id only."""
        return self._cancel_send(intent, market)

    def login(self) -> None:
        """R123: Prism login; the JWT stays in the order client's memory."""
        self.orders.login()


def _printable(text: str | None, limit: int = 300) -> str:
    """A server or refusal text for a log line: printable characters only, one line, cut to `limit`."""
    return " ".join("".join(c if c.isprintable() else " " for c in (text or "")).split())[:limit]


def _hold(d: Decision, code: str) -> Decision:
    return dataclasses.replace(d, kind=DecisionKind.HOLD, code=code, reason=f"{d.reason}; not sent: {code}",
                               quote=None, take=None, reprice_id=None, reprice_phase=None)


def _as_sent(d: Decision, q: QuotePair, rested: set[Side], held: dict[Side, str], fail: str | None) -> Decision:
    if not rested:
        code = fail or next(iter(held.values()), None)
        return _hold(d, code) if code else d
    if not held:
        return d
    side, code = next(iter(held.items()))
    one = QuotePair(bid=q.bid if "BUY_YES" in rested else None, ask=q.ask if "BUY_NO" in rested else None,
                    size=q.size)
    other = "bid" if side == "BUY_YES" else "ask"
    return dataclasses.replace(d, quote=one, code=f"one_sided_{code}",
                               reason=f"{d.reason}; {other} held: {code}")


def cancel_all_and_wait(
    read: PrismRead, ex: Executor, evm_address: str, missed_reads: int, timeout_s: float, poll_s: float = 2.0
) -> int:
    """R27: cancel every own open intent the VENUE lists (GetUserPortfolio, not the ledger), then wait until
    `missed_reads` rounds in a row (portfolio + books) no longer show any of them, at most `timeout_s`.
    Returns the own resting count left (> 0 -> the caller halts `resting_after_cancel_all`)."""
    start = ex.clock()
    targets: set[IntentId] = set()
    sent: dict[IntentId, int] = {}
    clear_rounds = 0
    last_left = 0
    while True:
        p = read.get_portfolio(evm_address)
        if p.read_ok:
            listed = {o.intent for o in p.open_intents}
            targets |= listed
            where: dict[IntentId, MarketId] = {}
            showing = set(listed)
            for m in read.get_markets():
                try:
                    book = read.get_book(m.market)
                except Exception:  # noqa: BLE001 - a failed read is not a clear read
                    showing |= targets
                    continue
                for o in book.orders:
                    if o.intent in targets:
                        showing.add(o.intent)
                        where[o.intent] = m.market
            before = set(getattr(ex.orders, "awaiting_step2", list)())
            ex.poll_step2_waits()  # ticket 30: step 2 for orders whose on-chain cancel the mirror now shows
            # still waiting: their step 2 is the poll's job; just sent by the poll: not sent again this round
            waiting = set(getattr(ex.orders, "awaiting_step2", list)()) | before
            # A slow cancel still shows in a book: send again only while the venue lists the intent as open.
            for i in sorted(listed | (showing - sent.keys())):
                if i in waiting:
                    continue
                if sent.get(i, 0) <= ex.policy.cancel_resend_max:
                    sent[i] = sent.get(i, 0) + 1
                    _cancel_one(ex, i, where.get(i))
                    if i in set(getattr(ex.orders, "awaiting_step2", list)()):
                        sent[i] -= 1  # a wait for the mirror or a NOT-YET reply is not a used send
            last_left = len(showing)
            if not targets:
                return 0  # the venue lists no own order: nothing to cancel or wait for
            clear_rounds = clear_rounds + 1 if not showing else 0
            if clear_rounds >= missed_reads:
                return 0
        if (ex.clock() - start).total_seconds() >= timeout_s:
            return last_left if p.read_ok else max(last_left, len(targets), 1)
        ex.sleep(poll_s)


def _cancel_one(ex: Executor, intent: IntentId, market: MarketId | None) -> None:
    try:
        o = ex.ledger.order(intent)
    except KeyError:
        if market is not None:
            ex.cancel_unknown(intent, market)
        return
    if o.state == OrderState.PENDING_CANCEL:
        if not ex.ledger.on_resend(intent, ex.clock()):  # recorded before it is sent (R17, R106)
            ex.ledger.on_cancel_result(intent, ex._cancel_send(intent, o.market), ex.clock())
    else:
        ex.cancel_intents([intent])


def stop(
    risk: RiskGate,
    read: PrismRead,
    ex: Executor,
    record: Callable[[StateChange], None],
    evm_address: str,
    cause: CauseTag,
    detail: str,
    who: Literal["gate", "operator-cli", "stop-endpoint"] = "gate",
    now: datetime | None = None,
    extra: Sequence[StoreEvent] = (),
) -> int:
    """R39 block-then-sweep. 1. HALTED is persisted first (with `extra`, e.g. the request_applied, in one
    transaction); from then on the gate holds every new order. 2. The `state` record goes out on its own thread, so a
    slow or hung HCS write never delays the sweep. 3. Queued executor HALTs are drained (gate 03 F2: halt_pending hands
    over to the gate with no gap). 4. The sweep: the startup cancel-all-and-wait (R27, the same cancel_intents path).
    Returns the own resting count left. Already HALTED: no second state record, the sweep still runs."""
    change = risk.halt(cause, detail, who, now, extra)
    sender: threading.Thread | None = None
    if change is not None:
        sender = threading.Thread(target=_record_quietly, args=(record, change), name="state-record", daemon=True)
        sender.start()
    for c, d in ex.take_halts():
        risk.halt(c, d, now=now)
    left = cancel_all_and_wait(read, ex, evm_address, ex.policy.gone_after_missed_reads, ex.policy.cancel_all_timeout_s)
    if sender is not None:
        sender.join(timeout=ex.policy.net_timeout_s)
    return left


def _record_quietly(record: Callable[[StateChange], None], change: StateChange) -> None:
    try:
        record(change)
    except Exception:  # noqa: BLE001 - the HALT is already in the Store; a failed record never stops the sweep
        return


def make_executor(p: Policy, orders: PrismOrders, read: PrismRead, ledger: OrderLedger, store: Store) -> Executor:
    """R40: the stop check reads the Store before EACH send: a `stop_request` newer than the last applied rearm
    blocks every place (cancels are never blocked)."""
    return Executor(orders, read, ledger, p, stop_requested=lambda: stop_pending(store))
