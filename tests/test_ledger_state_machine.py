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
    Prob,
    Side,
    SubmitResult,
    Usd,
)
from mercatrix.ledger import EPS, FINISHED, OrderLedger, PlaceRefused, fill_id, signed_size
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
        self.filled_seen: dict[IntentId, float] = {}
        self.finished: set[IntentId] = set()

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

    # --- rules --------------------------------------------------------------------------------

    @rule(market=market_st, side=side_st, cents=st.integers(1, 99), size=st.sampled_from([1.0, 2.0]),
          ack=st.sampled_from(["ACCEPTED", "ACCEPTED", "UNKNOWN", "REJECTED", None]))
    def place(self, market: MarketId, side: Side, cents: int, size: float, ack: str | None) -> None:
        i = IntentId(f"i-{self.n:04d}")
        self.n += 1
        blocked = any(o.state == OrderState.PENDING_CANCEL for o in self._orders(market))
        rid = None
        rep = self.led.view().repricing.get(market)
        if rep is not None and rep[0] == "ready":
            rid = rep[1]
        try:
            self.led.before_send(i, market, side, Micros(cents * 10_000), Usd(size), Prob(0.5), self.now, rid)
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
        live = [o for o in self._orders() if o.state in LIVE_STATES and o.filled < o.size - EPS]
        if not live:
            return
        o = data.draw(st.sampled_from(live))
        cum = o.size if full else round(o.filled + (o.size - o.filled) / 2, 6)
        f = FillEvent(fill_id(o.intent, cum), o.intent, o.market, o.side, Usd(cum - o.filled), o.price, Usd(0.0))
        assert self.led.on_fill(f, self.now) is True
        assert self.led.on_fill(f, self.now) is False  # the same fill from a second source

    @rule(market=market_st, data=st.data())
    def book_read(self, market: MarketId, data: st.DataObject) -> None:
        """One good read of one market's book: each live order is shown (hit) or not (miss); a shown order may
        show more filled size."""
        self._step(1.0)
        shown: list[BookOrder] = []
        for o in self._orders(market):
            if o.state not in LIVE_STATES or not data.draw(st.booleans()):
                continue
            filled = o.filled
            if data.draw(st.booleans()):
                filled = round(o.filled + (o.size - o.filled) * data.draw(st.sampled_from([0.25, 1.0])), 6)
            shown.append(BookOrder(o.intent, OWNER, o.side, o.price, o.size, Usd(filled), Usd(o.size - filled),
                                   None))
        problems = self.led.reconcile({market: Book(market, tuple(shown), self.now)}, Portfolio((), {}, True),
                                      self.now)
        assert problems == []  # the venue only ever shows our own live orders as we sent them
        for x in shown:
            if x.filled >= x.size - EPS:
                assert self.led.order(x.intent).state == OrderState.FILLED

    @rule()
    def read_failed(self) -> None:
        before = [(o.intent, o.state, o.missed_reads) for o in self._orders()]
        self.led.on_read_failed()
        assert [(o.intent, o.state, o.missed_reads) for o in self._orders()] == before

    @rule(outcome=st.sampled_from(["placed", "gate_drop", "would_cross", "hold", "send_failed"]))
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
    def money_is_consistent(self) -> None:
        v = self.led.view()
        fills = list(self.led.fills())
        assert len({f.fill_id for f in fills}) == len(fills) == len(list(self.store.events("fill")))
        for m in MARKETS:
            want = sum(signed_size(f.side, f.shares_usd) for f in fills if f.market == m)
            assert abs(v.inventory.get(m, 0.0) - want) < 1e-6
            rest = sum(o.size - o.filled for o in v.orders if o.market == m and o.state in LIVE_STATES)
            assert abs(v.exposure(m) - (abs(v.inventory.get(m, 0.0)) + rest)) < 1e-9
        for o in self._orders():
            got = sum(f.shares_usd for f in fills if f.intent == o.intent)
            assert abs(o.filled - got) < 1e-6 and o.filled <= o.size + EPS

    @invariant()
    def no_regressions(self) -> None:
        for o in self._orders():
            assert o.filled >= self.filled_seen.get(o.intent, 0.0) - EPS  # filled never decreases
            self.filled_seen[o.intent] = o.filled
            if o.intent in self.finished:
                assert o.state in FINISHED  # a finished order never comes back
            if o.state in FINISHED:
                self.finished.add(o.intent)
            assert o.cancel_sends <= self.policy.cancel_resend_max
            assert o.state != OrderState.FAILED or o.ack_at is None  # FAILED only from an explicit reject


def test_ledger_state_machine() -> None:
    run_state_machine_as_test(LedgerMachine, settings=settings(stateful_step_count=STATEFUL_STEP_COUNT))
