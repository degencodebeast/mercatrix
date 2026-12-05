"""R107 (H8): the stateful property test over the ledger and repricing. Ticket 2 rules: place; cancel (reprice or
not); cancel rejected; fill (partial or full, also during PENDING_CANCEL); book read hit or miss; failed read;
tick (cancel resends, reprice place phase). Tickets 4a and 4b add the request, restart, cap and cash rules.
Step counts come from the Hypothesis profile (conftest STATEFUL_STEP_COUNT: default 50, deep 200)."""

from __future__ import annotations

from datetime import datetime, timedelta

from conftest import STATEFUL_STEP_COUNT
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test
from ledger_helpers import OWNER, T0

from mercatrix.domain import (
    LIVE_STATES,
    Book,
    BookOrder,
    FillEvent,
    IntentId,
    MarketId,
    Micros,
    OrderState,
    OwnOrder,
    Portfolio,
    PrismKey,
    Prob,
    Shares,
    Side,
    SubmitResult,
    Usd,
    exposure_usd,
    usd_micros,
    yes_price_of,
)
from mercatrix.ledger import (
    FINISHED,
    SHARE_TOL,
    OrderLedger,
    PlaceRefused,
    fill_id,
    net_usd,
    position_key,
    signed_size,
)
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore

MARKETS = (MarketId("m-a"), MarketId("m-b"))
market_st = st.sampled_from(MARKETS)
side_st: st.SearchStrategy[Side] = st.sampled_from(("BUY_YES", "BUY_NO"))


class LedgerMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.policy = Policy(mode="PAPER")
        self.store = SqliteStore(":memory:")
        self.led = OrderLedger(self.policy, self.store)
        self.now: datetime = T0
        self.n = 0
        self.filled_seen: dict[IntentId, int] = {}
        self.finished: set[IntentId] = set()
        self.venue_pos: dict[PrismKey, int] = {}  # the venue's truth: positions in the portfolio read
        self.reported: set[tuple[str, IntentId]] = set()
        self.after_tick = False

    # --- helpers ------------------------------------------------------------------------------

    def _orders(self, market: MarketId | None = None) -> list[OwnOrder]:
        return [o for o in (self.led.order(i) for i in self._ids()) if market is None or o.market == market]

    def _ids(self) -> list[IntentId]:
        return [IntentId(f"i-{k:04d}") for k in range(self.n) if self._known(IntentId(f"i-{k:04d}"))]

    def _known(self, i: IntentId) -> bool:
        try:
            self.led.order(i)
        except KeyError:
            return False
        return True

    def _step(self, s: float = 10.0) -> None:
        self.now += timedelta(seconds=s)
        self.after_tick = False

    def _grow(self, key: PrismKey, size: int) -> None:
        self.venue_pos[key] = self.venue_pos.get(key, 0) + size

    def _once(self, out: list[str], cause: str, intent: IntentId) -> None:
        if (cause, intent) not in self.reported:
            self.reported.add((cause, intent))
            out.append(cause)

    # --- rules --------------------------------------------------------------------------------

    @rule(market=market_st, side=side_st, cents=st.integers(1, 99), size=st.sampled_from([1_000_000, 2_222_222]),
          ack=st.sampled_from(["ACCEPTED", "ACCEPTED", "UNKNOWN", "REJECTED", None]))
    def place(self, market: MarketId, side: Side, cents: int, size: int, ack: str | None) -> None:
        self.after_tick = False
        i = IntentId(f"i-{self.n:04d}")
        self.n += 1
        blocked = any(o.state == OrderState.PENDING_CANCEL for o in self._orders(market))
        rid = None
        rep = self.led.view().repricing.get(market)
        if rep is not None and rep[0] == "ready":
            rid = rep[1]
        try:
            self.led.before_send(i, market, side, Micros(cents * 10_000), Shares(size), Prob(0.5), self.now, rid)
        except PlaceRefused:
            assert blocked, "place refused with no PENDING_CANCEL order on the market"
            assert not self._known(i)
            return
        assert not blocked, "new place on a market while one of its orders is PENDING_CANCEL"
        if rid is not None:
            assert market not in self.led.view().repricing  # the place phase ends the Reprice
        if ack is not None:
            self.led.on_submit(i, SubmitResult(i, None, ack), self.now)  # type: ignore[arg-type]

    @rule(market=market_st, reprice=st.booleans(), data=st.data())
    def cancel(self, market: MarketId, reprice: bool, data: st.DataObject) -> None:
        self.after_tick = False
        live = [o for o in self._orders(market) if o.state in LIVE_STATES and o.state != OrderState.PENDING_CANCEL]
        if not live:
            return
        if reprice and market not in self.led.view().repricing:
            chosen = live  # a Reprice cancels every live order of the market, one tag: the lowest id
            tag: IntentId | None = min(o.intent for o in chosen)
        else:
            chosen = [data.draw(st.sampled_from(live))]
            tag = None
        for o in chosen:
            self.led.before_cancel(o.intent, self.now, tag)
            r = data.draw(st.sampled_from(["ACCEPTED", "UNKNOWN"]))
            assert self.led.on_cancel_result(o.intent, SubmitResult(o.intent, None, r), self.now) is None  # type: ignore[arg-type]
            assert self.led.order(o.intent).state == OrderState.PENDING_CANCEL  # an ack is not final

    @rule(data=st.data())
    def cancel_rejected(self, data: st.DataObject) -> None:
        self.after_tick = False
        pend = [o for o in self._orders() if o.state == OrderState.PENDING_CANCEL]
        if not pend:
            return
        o = data.draw(st.sampled_from(pend))
        back = self.led.on_cancel_result(o.intent, SubmitResult(o.intent, None, "REJECTED"), self.now)
        after = self.led.order(o.intent)
        assert after.state in (OrderState.OPEN, OrderState.PARTIAL) and after.reprice_tag is None
        tagged_left = any(x.reprice_tag is not None for x in self._orders(o.market))
        assert back == (o.market if o.reprice_tag is not None and not tagged_left else None)

    @rule(data=st.data(), full=st.booleans())
    def fill(self, data: st.DataObject, full: bool) -> None:
        self.after_tick = False
        live = [o for o in self._orders() if o.state in LIVE_STATES and o.size - o.filled >= 2]
        if not live:
            return
        o = data.draw(st.sampled_from(live))
        cum = Shares(o.size if full else o.filled + (o.size - o.filled) // 2)
        f = FillEvent(fill_id(o.intent, cum), o.intent, o.market, o.side, Shares(cum - o.filled), o.price, Usd(0.0))
        assert self.led.on_fill(f, self.now) is True
        assert self.led.on_fill(f, self.now) is False  # the same fill from a second source
        self._grow(position_key(o.market, o.side), cum - o.filled)

    @rule(market=market_st, data=st.data())
    def book_read(self, market: MarketId, data: st.DataObject) -> None:
        """One good read of one market's book and the portfolio. Each live order is shown (hit) or not (miss); a
        shown order may show more filled size (shares_filled). An OPEN or PARTIAL order that this read makes
        gone may have been filled by the venue in full, in half or not at all (R128). The expected problems
        come from this model, not from the ledger."""
        self._step(1.0)
        n_gone = self.policy.gone_after_missed_reads
        shown: list[BookOrder] = []
        expect: list[str] = []
        gone: dict[PrismKey, list[tuple[OwnOrder, str]]] = {}
        for o in self._orders(market):
            if o.state not in LIVE_STATES:
                continue
            key = position_key(o.market, o.side)
            if data.draw(st.booleans()):  # hit
                filled = o.filled
                if data.draw(st.booleans()):
                    rest = o.size - o.filled
                    filled = o.filled + (rest if data.draw(st.booleans()) else rest // 4)
                    self._grow(key, filled - o.filled)
                shown.append(BookOrder(o.intent, OWNER, o.side, o.price, o.size, Shares(filled),
                                       Shares(o.size - filled), None))
                if (filled < o.size and o.state == OrderState.PENDING_CANCEL
                        and o.cancel_sends >= self.policy.cancel_resend_max and o.cancel_sent_at is not None
                        and (self.now - o.cancel_sent_at).total_seconds() >= self.policy.cancel_resend_after_s):
                    self._once(expect, "cancel_not_working", o.intent)
            elif o.state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT):
                late = (self.now - o.created_at).total_seconds() >= self.policy.pending_lookup_after_s
                if late and o.missed_reads + 1 >= n_gone:
                    self._once(expect, "unknown_submit", o.intent)
            elif o.state in (OrderState.OPEN, OrderState.PARTIAL) and o.missed_reads + 1 >= n_gone:
                rest = o.size - o.filled
                growth = {"full": rest, "half": rest // 2, "none": 0}[data.draw(st.sampled_from(["full", "half", "none"]))]
                self._grow(key, growth)
                gone.setdefault(key, []).append((o, growth))
        for orders in gone.values():
            o, growth = orders[0]
            if len(orders) >= 2 or growth < o.size - o.filled - SHARE_TOL:
                expect.append("reconcile_mismatch")
        positions = {k: Shares(v) for k, v in self.venue_pos.items()}
        problems = self.led.reconcile({market: Book(market, tuple(shown), self.now)},
                                      Portfolio((), positions, True), self.now)
        assert sorted(c for c, _ in problems) == sorted(expect)
        for x in shown:
            if x.filled >= x.size:
                assert self.led.order(x.intent).state == OrderState.FILLED
        for orders in gone.values():
            for o, growth in orders:
                after = self.led.order(o.intent)
                if len(orders) == 1 and growth >= o.size - o.filled - SHARE_TOL:
                    assert (after.state, after.filled) == (OrderState.FILLED, o.size)  # inferred at limit price
                    assert [f.price for f in self.led.fills() if f.intent == o.intent][-1] == o.price
                elif len(orders) == 1:
                    assert after.state == OrderState.CANCELED
                    assert after.filled == o.filled + (growth if growth > SHARE_TOL else 0)
                else:
                    assert (after.state, after.filled) == (OrderState.CANCELED, o.filled)

    @rule()
    def read_failed(self) -> None:
        self.after_tick = False
        before = [(o.intent, o.state, o.missed_reads) for o in self._orders()]
        self.led.on_read_failed()
        assert [(o.intent, o.state, o.missed_reads) for o in self._orders()] == before

    @rule(outcome=st.sampled_from(["placed", "gate_drop", "would_cross", "hold", "stopped", "partial", "error"]))
    def tick(self, outcome: str) -> None:
        """Ledger part of one tick: cancel resends due, then the place phase of every `ready` market ends in
        the same tick, whatever its outcome."""
        self._step(10.0)
        for i in self.led.due_resends(self.now):
            before = self.led.order(i).cancel_sends
            assert self.led.on_resend(i, self.now) is False
            assert self.led.order(i).cancel_sends == before + 1
        for m, (state, rid) in self.led.view().repricing.items():
            if state == "ready":
                self.led.reprice_finished(m, rid, outcome, self.now)  # type: ignore[arg-type]
                assert m not in self.led.view().repricing
        self.after_tick = True

    # --- invariants ---------------------------------------------------------------------------

    @invariant()
    def repricing_needs_tagged_orders(self) -> None:
        v = self.led.view()
        for m, (state, tag) in v.repricing.items():
            tagged = [o for o in v.orders if o.market == m and o.reprice_tag is not None]
            assert tagged, f"market {m} is {state} with zero tagged orders"
            assert tag == min(o.reprice_tag for o in tagged if o.reprice_tag is not None)
            pend = any(o.state == OrderState.PENDING_CANCEL for o in tagged)
            assert (state == "cancel_pending") == pend
        for m in MARKETS:  # the same rule computed here, from every order of the run
            tagged = [o for o in self._orders(m) if o.reprice_tag is not None]
            if any(o.state == OrderState.PENDING_CANCEL for o in tagged):
                assert v.repricing.get(m, ("none", None))[0] == "cancel_pending"
            elif tagged and all(o.state in (OrderState.CANCELED, OrderState.FILLED) for o in tagged):
                assert v.repricing.get(m, ("none", None))[0] == "ready"  # FILLED and CANCELED both count as gone (H2)
            else:
                assert m not in v.repricing

    @invariant()
    def no_ready_after_tick(self) -> None:
        """Q-02-4: after a tick no market is `ready`; its Reprice ended in that tick."""
        if self.after_tick:
            assert all(st_ != "ready" for st_, _ in self.led.view().repricing.values())

    @invariant()
    def money_is_consistent(self) -> None:
        v = self.led.view()
        fills = list(self.led.fills())
        assert len({f.fill_id for f in fills}) == len(fills) == len(list(self.store.events("fill")))
        for m in MARKETS:
            assert self.led.position(m) == sum(signed_size(f.side, f.shares) for f in fills if f.market == m)
            inv = v.inventory.get(m, Usd(0.0))
            assert usd_micros(inv) == usd_micros(net_usd(self.led.position(m), self.led.entry_price(m)))
            rest = sum(usd_micros(exposure_usd(Shares(o.size - o.filled), o.side, yes_price_of(o.side, o.price)))
                       for o in v.orders if o.market == m and o.state in LIVE_STATES)
            assert usd_micros(v.exposure(m)) == abs(usd_micros(inv)) + rest
        for o in self._orders():
            assert o.filled == sum(f.shares for f in fills if f.intent == o.intent) and o.filled <= o.size

    @invariant()
    def no_regressions(self) -> None:
        for o in self._orders():
            assert o.filled >= self.filled_seen.get(o.intent, 0)  # filled never decreases
            self.filled_seen[o.intent] = o.filled
            if o.intent in self.finished:
                assert o.state in FINISHED  # a finished order never comes back
            if o.state in FINISHED:
                self.finished.add(o.intent)
            assert o.cancel_sends <= self.policy.cancel_resend_max
            assert o.state != OrderState.FAILED or o.ack_at is None  # FAILED only from an explicit reject


def test_ledger_state_machine() -> None:
    run_state_machine_as_test(LedgerMachine, settings=settings(stateful_step_count=STATEFUL_STEP_COUNT, report_multiple_bugs=False))
