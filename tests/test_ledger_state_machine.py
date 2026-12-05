"""R107 (H8): the stateful property test over the ledger and repricing. Ticket 2 rules: place; cancel (reprice or
not); cancel rejected; fill (partial or full, also during PENDING_CANCEL); book read hit or miss; failed read;
tick (cancel resends, reprice place phase). Ticket 4a: every place goes through the RiskGate (cap rule); stop and
rearm requests applied by agent.apply_request_events; breaker trips; restart (ledger and gate rebuilt from the Store,
then cancel-all). Ticket 4b adds the cash rule.
Step counts come from the Hypothesis profile (conftest STATEFUL_STEP_COUNT: default 50, deep 200)."""

from __future__ import annotations

from datetime import datetime, timedelta

from conftest import STATEFUL_STEP_COUNT
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule, run_state_machine_as_test
from ledger_helpers import OWNER, T0

from mercatrix.agent import apply_request_events
from mercatrix.domain import (
    LIVE_STATES,
    Book,
    BookOrder,
    Decision,
    DecisionKind,
    FillEvent,
    IntentId,
    LossView,
    MarketId,
    Micros,
    OrderState,
    OwnOrder,
    Portfolio,
    PreflightCheck,
    PreflightReport,
    PrismKey,
    Prob,
    QuotePair,
    Shares,
    Side,
    StateChange,
    SubmitResult,
    TradingState,
    Usd,
    exposure_usd,
    usd_micros,
    yes_price_of,
)
from mercatrix.ledger import (
    FINISHED,
    OrderLedger,
    PlaceRefused,
    fill_id,
    net_usd,
    position_key,
    signed_size,
)
from mercatrix.policy import Policy
from mercatrix.risk import RearmRefused, RiskGate, cash_ledger
from mercatrix.store import SqliteStore, StoreEvent

MARKETS = (MarketId("m-a"), MarketId("m-b"))
market_st = st.sampled_from(MARKETS)
side_st: st.SearchStrategy[Side] = st.sampled_from(("BUY_YES", "BUY_NO"))
PASS = PreflightReport((PreflightCheck("all", "PASS", ""),), True)
GATE_HOLDS = {"halted", "inventory_limit", "capital_cap", "reducing"}


class FreshFeeds:
    """No stale reference: the machine passes no refs, so the gate never asks."""

    def is_stale(self, *a: object) -> bool:
        return False


class LedgerMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        # caps roomy enough for the ledger rules (orders up to USD 2.2) and still reached in a run
        self.policy = Policy(mode="PAPER", capital_cap_usd=Usd(6.0), max_inventory_usd_per_market=Usd(3.0))
        self.store = SqliteStore(":memory:")
        self.led = OrderLedger(self.policy, self.store)
        self.gate = RiskGate(self.policy, self.store)
        self.shrinking: set[IntentId] = set()  # placed as an order that only shrinks |inventory| (cap-exempt, R45)
        self.requests: list[str] = []
        self.req_n = 0
        self.now: datetime = T0
        self.n = 0
        self.filled_seen: dict[IntentId, int] = {}
        self.finished: set[IntentId] = set()
        # the venue's truth, which the ledger only sees through book and portfolio reads
        self.at_venue: dict[IntentId, bool] = {}
        self.removed: set[IntentId] = set()  # filled in full, cancel landed, or dropped by the venue
        self.vf: dict[IntentId, int] = {}  # venue filled micro-shares per order
        self.venue_pos: dict[PrismKey, int] = {}
        self.unseen: set[IntentId] = set()  # venue fills after the last read that showed the order
        self.read_done = False  # a good portfolio read happened in this run
        self.placed_before_read: set[IntentId] = set()
        self.reported: set[tuple[str, IntentId]] = set()
        self.halted = False
        self.after_tick = False
        self.adjustments: dict[str, int] = {}  # R100: request_id -> micro-USD, the model of the deduped fold
        self.adj_n = 0

    @initialize()
    def cash_baseline(self) -> None:
        """R100: the baseline is written once, at the first start."""
        self.store.append(StoreEvent("cash_baseline", self.now, {"usdc": 100.0}))

    @initialize()
    def first_read(self) -> None:
        """The tick reads before it places, so R128 baselines are known (unknown: test_unknown_baseline_halts)."""
        assert self.led.reconcile({}, Portfolio((), {}, True), self.now) == []
        self.read_done = True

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

    def _venue_live(self, o: OwnOrder) -> bool:
        return self.at_venue.get(o.intent, False) and o.intent not in self.removed

    def _venue_fill(self, o: OwnOrder, amount: int) -> None:
        self.vf[o.intent] = self.vf.get(o.intent, 0) + amount
        self.unseen.add(o.intent)
        key = position_key(o.market, o.side)
        self.venue_pos[key] = self.venue_pos.get(key, 0) + amount
        if self.vf[o.intent] >= o.size:
            self.removed.add(o.intent)  # a filled order leaves the book and the open intents

    def _once(self, out: list[str], cause: str, intent: IntentId) -> None:
        if (cause, intent) not in self.reported:
            self.reported.add((cause, intent))
            out.append(cause)

    # --- rules: our side ------------------------------------------------------------------------

    @rule(market=market_st, side=side_st, cents=st.integers(1, 99), size=st.sampled_from([1_000_000, 2_222_222]),
          ack=st.sampled_from(["ACCEPTED", "ACCEPTED", "UNKNOWN", "REJECTED", None]), arrived=st.booleans())
    def place(self, market: MarketId, side: Side, cents: int, size: int, ack: str | None, arrived: bool) -> None:
        self.after_tick = False
        i = IntentId(f"i-{self.n:04d}")
        self.n += 1
        blocked = any(o.state == OrderState.PENDING_CANCEL for o in self._orders(market))
        v = self.led.view()
        yes = yes_price_of(side, Micros(cents * 10_000))
        usd = exposure_usd(Shares(size), side, yes)
        q = QuotePair(yes if side == "BUY_YES" else None, yes if side == "BUY_NO" else None, usd)
        d = Decision(market, DecisionKind.QUOTE, "quote", "q", None, None, Prob(0.5), None, None, q, None)
        (out,) = self.gate.check([d], v, FreshFeeds(), LossView(Usd(0.0), Usd(0.0), self.now), self.now,  # type: ignore[arg-type]
                                 refs={}).approved
        if out.quote is None:
            assert out.code in GATE_HOLDS, out.code
            return
        assert self.gate.state()[0] != TradingState.HALTED, "the gate let a new order out while HALTED"
        inv = usd_micros(v.inventory.get(market, Usd(0.0)))
        after = inv + (1 if side == "BUY_YES" else -1) * usd_micros(usd)
        shrinks = abs(after) < abs(inv)
        if not shrinks:
            assert abs(after) <= usd_micros(self.policy.max_inventory_usd_per_market)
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
        # an unknown or lost reply may or may not have reached the venue; a rejection never did
        if shrinks:
            self.shrinking.add(i)
        self.at_venue[i] = ack == "ACCEPTED" or (ack != "REJECTED" and arrived)
        if not self.read_done:
            self.placed_before_read.add(i)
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
        pend = [o for o in self._orders() if o.state == OrderState.PENDING_CANCEL and self._venue_live(o)]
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
        """A fill the ledger is told about directly (executor or portfolio), also while PENDING_CANCEL."""
        self.after_tick = False
        live = [o for o in self._orders() if o.state in LIVE_STATES and self._venue_live(o)
                and self.vf.get(o.intent, 0) == o.filled and o.size - o.filled >= 2]
        if not live:
            return
        o = data.draw(st.sampled_from(live))
        amount = o.size - o.filled if full else (o.size - o.filled) // 2
        cum = Shares(o.filled + amount)
        f = FillEvent(fill_id(o.intent, cum), o.intent, o.market, o.side, Shares(amount), o.price, Usd(0.0))
        self._venue_fill(o, amount)
        self.unseen.discard(o.intent)  # told directly
        assert self.led.on_fill(f, self.now) is True
        assert self.led.on_fill(f, self.now) is False  # the same fill from a second source

    # --- rules: the venue (not seen by the ledger until a read) ---------------------------------

    @rule(data=st.data(), full=st.booleans())
    def venue_fill(self, data: st.DataObject, full: bool) -> None:
        """The venue fills one of our orders, also one in PENDING_CANCEL; nobody tells the ledger."""
        self.after_tick = False
        live = [o for o in self._orders() if o.state in LIVE_STATES and self._venue_live(o)
                and o.size - self.vf.get(o.intent, 0) >= 2]
        if not live:
            return
        o = data.draw(st.sampled_from(live))
        rest = o.size - self.vf.get(o.intent, 0)
        self._venue_fill(o, rest if full else rest // 2)

    @rule(data=st.data())
    def cancel_lands(self, data: st.DataObject) -> None:
        """The venue removes a PENDING_CANCEL order (it may have filled part or all of it first). A venue drop of
        an order we did not cancel always HALTs; unit tests cover it (test_gone_no_growth_halts), so the machine
        leaves it out and its oracle stays on longer."""
        self.after_tick = False
        live = [o for o in self._orders() if o.state == OrderState.PENDING_CANCEL and self._venue_live(o)]
        if live:
            self.removed.add(data.draw(st.sampled_from(live)).intent)

    @rule(market=market_st, data=st.data())
    def book_read(self, market: MarketId, data: st.DataObject) -> None:
        """One good read of one market's book and the portfolio. The open intents list every order the venue
        holds, with the venue's shares_filled; the book may also show it, often lagging (the ledger's old filled
        amount). An order the venue does not hold is missed."""
        self._step(1.0)
        book: list[BookOrder] = []
        port: list[BookOrder] = []
        permitted: set[str] = set()
        missed: list[OwnOrder] = []
        for o in self._orders(market):
            if o.state not in LIVE_STATES:
                continue
            if not self._venue_live(o):
                missed.append(o)
                if o.state in (OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT):
                    permitted.add("unknown_submit")
                continue
            vf = self.vf.get(o.intent, 0)
            if data.draw(st.booleans()):
                lag = data.draw(st.sampled_from([o.filled, o.filled, vf]))
                book.append(BookOrder(o.intent, OWNER, o.side, o.price, o.size, Shares(lag), Shares(o.size - lag),
                                      None))
            port.append(BookOrder(o.intent, OWNER, o.side, o.price, o.size, Shares(vf), Shares(o.size - vf), None))
            if o.state == OrderState.PENDING_CANCEL and o.cancel_sends >= self.policy.cancel_resend_max:
                permitted.add("cancel_not_working")
        for o in missed:  # when a HALT may come from R128 (the venue cannot be read to the share)
            key = position_key(o.market, o.side)
            same_key = [x for x in self._orders(market) if x.state in LIVE_STATES and x.intent != o.intent
                        and position_key(x.market, x.side) == key]
            if (o.intent in self.placed_before_read
                    or (o.state in (OrderState.OPEN, OrderState.PARTIAL) and self.vf.get(o.intent, 0) < o.size)
                    or any(self.vf.get(x.intent, 0) > x.filled or not self._venue_live(x) for x in same_key)):
                permitted.add("reconcile_mismatch")
        if self.halted:  # after a HALT the ledger may report follow-on mismatches on the same window
            permitted.add("reconcile_mismatch")
        positions = {k: Shares(v) for k, v in self.venue_pos.items()}
        problems = self.led.reconcile({market: Book(market, tuple(book), self.now)},
                                      Portfolio(tuple(port), positions, True), self.now)
        self.read_done = True
        self.unseen -= {x.intent for x in port}  # the portfolio showed the venue's shares_filled
        causes = {c for c, _ in problems}
        assert causes <= permitted, f"HALT {problems} with no venue reason"
        if problems:
            self.halted = True
        for o in self._orders(market):  # a shown order takes the max of the book and shares_filled (F1)
            if o.intent in {x.intent for x in book + port} and o.state not in FINISHED:
                assert o.filled == max([o.filled] + [x.filled for x in book + port if x.intent == o.intent])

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

    # --- rules: requests, breaker, restart (ticket 4a) ------------------------------------------

    @rule(source=st.sampled_from(["cli", "web"]))
    def stop_request(self, source: str) -> None:
        self.req_n += 1
        rid = f"s-{self.req_n}"
        self.store.append(StoreEvent("stop_request", self.now, {"request_id": rid, "source": source}))
        self.requests.append(rid)

    @rule(older=st.booleans())
    def rearm_request(self, older: bool) -> None:
        self.req_n += 1
        rid = f"r-{self.req_n}"
        at = self.now - timedelta(seconds=5) if older else self.now  # an earlier `at` must not change the order (seq)
        self.store.append(StoreEvent("rearm_request", at, {"request_id": rid, "ack": "yes"}))
        self.requests.append(rid)

    def _sweep(self) -> None:
        """The stop sweep: cancel every live own order by id (the startup cancel-all path)."""
        for i in self.led.cancel_all_ids():
            o = self.led.order(i)
            if o.state == OrderState.PENDING_CANCEL:
                continue
            self.led.before_cancel(i, self.now, None)
            self.led.on_cancel_result(i, SubmitResult(i, None, "ACCEPTED"), self.now)

    @rule()
    def apply_requests(self) -> None:
        self.after_tick = False
        self._step(1.0)
        stops: list[str] = []

        def stop(cause: object, detail: str, who: object, extra: list[StoreEvent]) -> None:
            assert self.gate.state()[0] != TradingState.HALTED  # R104: no second stop
            self.gate.halt(cause, detail, who, self.now, extra)  # type: ignore[arg-type]
            stops.append(detail)
            self._sweep()

        def rearm(e: StoreEvent, now: datetime, applied: object) -> StateChange | None:
            own = sum(1 for o in self._orders() if o.state in LIVE_STATES and self._venue_live(o))
            try:
                return self.gate.rearm("ack", PASS, LossView(Usd(0.0), Usd(0.0), now), own, now,
                                       [applied("applied")], req_seq=e.seq)  # type: ignore[operator]
            except RearmRefused as x:
                self.store.append(applied(f"refused: {x}"))  # type: ignore[operator]
                return None

        rearmed = apply_request_events(self.store, self.gate, self.now, stop, rearm)  # type: ignore[arg-type]
        applied = [str(e.data["request_id"]) for e in self.store.events("request_applied")]
        assert sorted(applied) == sorted(self.requests), "a request not applied exactly once"
        if stops and not rearmed:  # a newer rearm in the same pass may lift the stop
            assert self.gate.state()[0] == TradingState.HALTED
        for c in rearmed:
            assert (c.old, c.new) == (TradingState.HALTED, TradingState.ACTIVE)

    @rule(usd=st.sampled_from([0.5, -0.25, 2.0]), duplicate=st.booleans())
    def cash_adjust(self, usd: float, duplicate: bool) -> None:
        """R100: `kit cash-adjust` always appends a request; the same request_id twice counts once."""
        self.after_tick = False
        if duplicate and self.adjustments:
            rid = sorted(self.adjustments)[-1]
            self.store.append(StoreEvent("cash_adjust_request", self.now, {"request_id": rid, "usd": 99.0}))
            return  # the first request with that id wins; the second adds nothing
        self.adj_n += 1
        rid = f"c-{self.adj_n}"
        self.adjustments[rid] = round(usd * 1_000_000)
        self.store.append(StoreEvent("cash_adjust_request", self.now, {"request_id": rid, "usd": usd}))

    @rule()
    def breaker_trip(self) -> None:
        before = self.gate.breaker_trips()
        self.gate.trip("stale_reference", "machine", self.now)
        assert self.gate.breaker_trips() == before + 1
        if self.gate.breaker_trips() >= self.policy.breaker_trips_to_halt:
            assert self.gate.state()[0] == TradingState.HALTED

    @rule()
    def restart(self) -> None:
        """A new process: ledger and gate rebuilt from the Store (the gate's state, cause and breaker count come back,
        R35), then the startup cancel-all (R27)."""
        self.after_tick = False
        gate_before = (self.gate.state(), self.gate.breaker_trips())
        # the same live orders and fills come back (their states follow the ledger's own rebuild rules, ticket 2)
        orders_before = {o.intent: o.filled for o in self._orders() if o.state in LIVE_STATES}
        self.led = OrderLedger(self.policy, self.store)
        self.gate = RiskGate(self.policy, self.store)
        assert (self.gate.state(), self.gate.breaker_trips()) == gate_before
        assert {o.intent: o.filled for o in self._orders() if o.state in LIVE_STATES} == orders_before
        self.read_done = False
        self.placed_before_read = set()
        self._sweep()

    # --- invariants ---------------------------------------------------------------------------

    @invariant()
    def cash_ledger_is_the_fold(self) -> None:
        """R100/R107: expected cash = baseline + deduped adjustments - fill costs - fees, also after a restart."""
        led = cash_ledger(self.store)
        assert led is not None
        spent = sum((f.shares * f.price + 500_000) // 1_000_000 + usd_micros(f.fee_usd)
                    for f in self.led.fills())  # half-up, as cash.py
        want = 100_000_000 + sum(self.adjustments.values()) - spent
        assert usd_micros(led.expected_usdc) == want
        assert usd_micros(led.adjustments_usdc) == sum(self.adjustments.values())

    @invariant()
    def exposure_within_cap(self) -> None:
        """R45: exposure never above the capital cap, apart from orders that only shrank |inventory| when placed
        (exempt from the cap)."""
        v = self.led.view()
        exempt = sum(usd_micros(exposure_usd(Shares(o.size - o.filled), o.side, yes_price_of(o.side, o.price)))
                     for o in v.orders if o.intent in self.shrinking and o.state in LIVE_STATES)
        assert usd_micros(v.exposure()) - exempt <= usd_micros(self.policy.capital_cap_usd)

    @invariant()
    def requests_applied_at_most_once(self) -> None:
        applied = [str(e.data["request_id"]) for e in self.store.events("request_applied")]
        assert len(applied) == len(set(applied))

    @invariant()
    def ledger_matches_venue(self) -> None:
        """F4 (R107): while not HALTED the ledger never counts a share the venue did not fill; a finished order,
        and a live order shown since its last venue fill, holds exactly the venue's filled amount; the net
        position equals the modelled venue position less the venue fills the ledger cannot have seen yet."""
        if self.halted:
            return
        for m in MARKETS:
            unseen = 0
            for o in self._orders(m):
                vf = self.vf.get(o.intent, 0)
                assert o.filled <= vf, f"{o.intent}: ledger {o.filled} > venue {vf}"
                if o.state in FINISHED or o.intent not in self.unseen:
                    assert o.filled == vf, f"{o.intent} ({o.state}) holds {o.filled}, venue filled {vf}"
                else:
                    unseen += signed_size(o.side, vf - o.filled)
            venue_net = self.venue_pos.get(PrismKey(m, "YES"), 0) - self.venue_pos.get(PrismKey(m, "NO"), 0)
            assert self.led.position(m) == venue_net - unseen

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
