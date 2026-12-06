"""Agent: one tick, single writer. `build()` is the one composition root (R90, R109). Lane 1.

build() reaches every part through a `make_*` factory, looked up on its module at call time, and the
tick calls the lane 2 functions (identity_check, ref_requests, fair_price, recheck) through their
modules too. Replacing a stub (or swapping a factory in a test) changes the agent with no edit here.
Ticket 1b wrote the tick order (R109, spec 7.1) and the basic run loop (R124). Ticket 4a added the
signals (R114), the stop and rearm requests (R104), the block-then-sweep stop (R39) and the shutdown (R42);
ticket 4b preflight, the loss fold and the policy commit rule.

Entry point (R125, ADR 0008): `python -m mercatrix.agent`.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import enum
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import mercatrix.feeds.hub
import mercatrix.identity.check
import mercatrix.identity.rules  # noqa: F401 (loads the submodule for identity.rules)
from mercatrix import cash as cash_mod
from mercatrix import executor as executor_mod
from mercatrix import feeds, identity
from mercatrix import hcslog as hcslog_mod
from mercatrix import ledger as ledger_mod
from mercatrix import llm as llm_mod
from mercatrix import policy as policy_mod
from mercatrix import preflight as preflight_mod
from mercatrix import pricer as pricer_mod
from mercatrix import review as review_mod
from mercatrix import risk as risk_mod
from mercatrix import store as store_mod
from mercatrix import strategy as strategy_mod
from mercatrix import venue as venue_mod
from mercatrix.domain import (
    LIVE_STATES,
    MICROS_PER_UNIT,
    Book,
    CauseTag,
    Decision,
    DecisionKind,
    FairPrice,
    IdentityResult,
    IntentId,
    LedgerView,
    MarketId,
    MarketStatus,
    MarketView,
    MatchClass,
    Micros,
    Portfolio,
    PreflightReport,
    PrismMarket,
    RefQuote,
    RepriceState,
    StateChange,
    Status,
    Strategy,
    SubmitResult,
    TradingState,
    Usd,
    exposure_usd,
    yes_price_of,
)
from mercatrix.executor import Executor
from mercatrix.feeds.hub import FeedHub
from mercatrix.hcslog import RecordLog
from mercatrix.identity.rules import RuleBook
from mercatrix.ledger import OrderLedger, RepriceOutcome
from mercatrix.policy import Policy
from mercatrix.pricer import PriceBook
from mercatrix.records import RecordFields, encode, iso_utc, run_ref
from mercatrix.review import Reviewer
from mercatrix.risk import RearmRefused, RiskGate
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.store import Store, StoreEvent
from mercatrix.termlog import TermPrinter, color_enabled
from mercatrix.venue.book import BookTracker
from mercatrix.venue.chain import Chain
from mercatrix.venue.prism_order_wire import DEFAULT_TTL_S
from mercatrix.venue.prism_read import PrismRead, PrismReadError
from mercatrix.venue.signer import AllowlistSigner

_LOG = logging.getLogger(__name__)

# The veto is offered only these (R68: Take and the first placement, a Quote or a Reprice place; Q-10-6). The
# reviewer's needs_review decides the rest: never a Reprice cancel (R71); a Pull or a stop never gets here.
REVIEWED_KINDS = review_mod.REVIEWED_KINDS
# R31: the references that price a market (their staleness Pulls it).
PRICING_MATCHES = frozenset({MatchClass.SAME, MatchClass.ADJUSTABLE, MatchClass.NO_REFERENCE})
Who = Literal["gate", "operator-cli", "stop-endpoint"]  # StateChange.who
# R104: the stop request's source names the cause and who (web /stop or the CLI).
STOP_SOURCES: dict[str, tuple[CauseTag, Who]] = {
    "web": ("stop_endpoint", "stop-endpoint"), "cli": ("operator_stop", "operator-cli")}
# Decisions the executor acts on; Hold and Refuse send nothing.
ACTING_KINDS = frozenset({DecisionKind.QUOTE, DecisionKind.REPRICE, DecisionKind.PULL, DecisionKind.TAKE})


STARTUP_READ_BACKOFF_S: tuple[float, ...] = (2.0, 4.0, 8.0, 16.0)  # waits between the 5 startup read tries
STARTUP_HALT_DETAIL_MAX = 200
BOOK_ERROR_DETAIL_MAX = 120
BOOK_LEVELS = 10  # levels per side that /status shows (ticket 26): about 0.6 KB per market
BOOK_UNAVAILABLE = "book_unavailable"  # Hold code: this market's book could not be read this tick


class _OpenMarkets:
    """The read port the startup cancel-all sees: the same reads, but only markets that are still open."""

    def __init__(self, read: PrismRead, open_markets: Callable[[Sequence[PrismMarket], datetime], list[PrismMarket]],
                 clock: Callable[[], datetime]) -> None:
        self._read, self._open, self._clock = read, open_markets, clock

    def get_markets(self) -> Sequence[PrismMarket]:
        return self._open(list(self._read.get_markets()), self._clock())

    def get_book(self, market: MarketId) -> Book:
        return self._read.get_book(market)

    def get_portfolio(self, evm_address: str) -> Portfolio:
        return self._read.get_portfolio(evm_address)


class Agent:
    def __init__(
        self,
        policy: Policy,
        policy_hash_hex: str,
        read: PrismRead,
        feeds: FeedHub,
        rules: RuleBook,
        prices: PriceBook,
        tracker: BookTracker,
        ledger: OrderLedger,
        strategy: Strategy,
        risk: RiskGate,
        reviewer: Reviewer,
        ex: Executor,
        log: RecordLog,
        store: Store,
        chain: Chain,
        signer: AllowlistSigner,
        rt: RuntimeConfig,
        uaid: str,
        run_id: str,
    ) -> None:
        self.policy = policy
        self.policy_hash_hex = policy_hash_hex
        self.read = read
        self.feeds = feeds
        self._loss_today: Usd | None = None  # the daily loss of the last tick, shown in /status
        self.rules = rules
        self.prices = prices
        self.tracker = tracker
        self.ledger = ledger
        self.strategy = strategy
        self.risk = risk
        self.reviewer = reviewer
        self.ex = ex
        self.log = log
        self.line_printer: Callable[[bytes, int | None], None] | None = None  # ticket 27: one terminal line per written record
        self._print_warned = False
        self._last_written_seq: int | None = None  # the newest sequence any write path got back (receipts only)
        self.store = store
        self.chain = chain
        self.signer = signer
        self.rt = rt
        self.uaid = uaid
        self.run_id = run_id
        self.ri = run_ref(run_id)  # R112: the one run join key, on every record
        self.config_seq: int | None = None  # HCS sequence of this run's `config` and `identity` records (Status)
        self.identity_seq: int | None = None
        self._ids: dict[MarketId, tuple[PrismMarket, list[IdentityResult], datetime]] = {}
        self._last: dict[MarketId, Decision] = {}
        self._stop = threading.Event()
        self._startup_halted = False
        self.clock: Callable[[], datetime] = lambda: datetime.now(UTC)  # stamps ticks and records only
        self.mono: Callable[[], float] = time.monotonic  # the run-loop schedule
        self.wait: Callable[[float], bool] = self._stop.wait  # returns True once a stop is asked
        self.cash_check = cash_mod.CashCheck(policy, store, chain, risk)  # R131
        self.fee_watch = cash_mod.FeeWatch(chain, rt.hcs_topic_id or "", store, log.last_sequence)  # R46
        # R38 (rearm): the preflight report; ticket 4b builds the real checks behind preflight.preflight
        self.preflight: Callable[[], PreflightReport] = lambda: preflight_mod.preflight(
            policy, policy_hash_hex, rt.policy_path, chain, log, store, signer)

    # --- lifecycle ----------------------------------------------------------------------------

    def startup(self, commit_policy: bool = False) -> None:
        """LIVE: Prism login first (R123: after preflight, before cancel-all and before any order; the JWT stays
        in memory). Then the `config` record (R112) before the first tick, then the startup cancel-all (R27):
        own resting > 0 after the timeout halts `resting_after_cancel_all`. Ticket 4b adds preflight, the
        process lock and the --commit-policy rule (R97). Ticket 5 adds the `identity` record (R47)."""
        if self.policy.mode == "LIVE":
            self.ex.login()  # LIVE: signs the challenge (R123); a failed login raises and the start stops here
        config = self.log.commit_policy(self.policy, self.policy_hash_hex, self.run_id)
        self._note_written(config)
        self.config_seq = config.sequence if config.status == "SUCCESS" else None
        if config.status == "SUCCESS":
            ident = self.log.commit_identity(self.uaid)  # R47: `identity` right after `config`
            self._note_written(ident)
            self.identity_seq = ident.sequence if ident.status == "SUCCESS" else None
        try:
            left = self._cancel_all_with_backoff()
        except PrismReadError as e:
            self._halt_startup_read(e)
            return
        if left:
            change = self.risk.halt("resting_after_cancel_all",
                                    f"{left} own orders still resting {self.policy.cancel_all_timeout_s:g} s "
                                    "after the startup cancel-all")
            if change is not None:
                self._submit(change, {"ri": self.ri})
        elif config.status != "SUCCESS":  # Q-05-2: no order without a logged `config` (R47); the cancel-all ran
            change = self.risk.halt("hcs_config_failed", f"config record receipt {config.status}")
            if change is not None:
                self._submit(change, {"ri": self.ri})

    def _cancel_all_with_backoff(self) -> int:
        """The startup cancel-all (R27). A failed Prism read is tried again after each wait in
        STARTUP_READ_BACKOFF_S (a stop during a wait ends the tries); the last failure is raised."""
        for delay in STARTUP_READ_BACKOFF_S:
            try:
                return executor_mod.cancel_all_and_wait(
                    _OpenMarkets(self.read, self._open_markets, self.clock), self.ex, self.rt.evm_address or "",
                    self.policy.gone_after_missed_reads, self.policy.cancel_all_timeout_s,
                )
            except PrismReadError:
                if self.wait(delay):
                    raise
        return executor_mod.cancel_all_and_wait(
            _OpenMarkets(self.read, self._open_markets, self.clock), self.ex, self.rt.evm_address or "",
            self.policy.gone_after_missed_reads, self.policy.cancel_all_timeout_s,
        )

    def _open_markets(self, markets: Sequence[PrismMarket], now: datetime) -> list[PrismMarket]:
        """Q-06e-1 A: no market that closes within one tick (closes_at <= now + tick_s): never polled, never quoted.
        Prism lists closed markets and answers GetBook "not found" for them. PAPER and LIVE alike."""
        cutoff = now + timedelta(seconds=self.policy.tick_s)
        return [m for m in markets if m.closes_at > cutoff]

    def _book_hold(self, market: MarketId, detail: str) -> Decision:
        f = self.prices.latest(market)
        return Decision(market, DecisionKind.HOLD, BOOK_UNAVAILABLE, f"book read failed: {detail}", None, None,
                        f.fair if f else None, f.u if f else None, None, None, None)

    def _halt_startup_read(self, e: PrismReadError) -> None:
        """A Prism read kept failing at startup: HALT with `startup_read_failed` and stay up (a crash loop would
        hammer the API). `run()` then only writes the HALTED status each tick; the operator reads the cause there."""
        cause: CauseTag = "venue_refused" if self._venue_refusal() else "startup_read_failed"
        detail = f"Prism read failed at startup: {e}"[:STARTUP_HALT_DETAIL_MAX]
        change = self.risk.halt(cause, detail)
        if change is not None:
            self._submit(change, {"ri": self.ri})
        self._startup_halted = True
        self._halted_status(self.clock(), cause)

    def _venue_refusal(self) -> str | None:
        """The 403 or 429 detail when Prism refused this process (sticky until a restart), else None."""
        refusal = getattr(getattr(self.ex, "orders", None), "refusal", None)  # test doubles have none
        return refusal.detail if refusal is not None else None

    def _halt_venue_refused(self, now: datetime, detail: str) -> list[Decision]:
        """HTTP 403 or 429 on any Prism call: HALT `venue_refused` (one state record), send nothing more, write the
        HALTED status. The flag is never cleared in this process, so a rearm cannot reopen the venue."""
        change = self.risk.halt("venue_refused", detail[:STARTUP_HALT_DETAIL_MAX])
        if change is not None:
            self._submit(change, {"ri": self.ri})
        self._chain_cancel_after_refusal()
        for c in self.apply_requests(now):  # HALTED first: a stop is a no-op, a rearm gets "restart the agent"
            self._submit(c, {"ri": self.ri})
        self._halted_status(now, self.risk.state()[1] or "venue_refused")
        return []

    def _chain_cancel_after_refusal(self) -> None:
        """The on-chain step 1 (Hedera, not Prism) once per open own order, so a refused account's orders lose
        their authorization. The order client keeps the once-only set; an error is never retried."""
        send = getattr(getattr(self.ex, "orders", None), "chain_cancel_after_refusal", None)
        if send is None:
            return
        for o in self.ledger.view().orders:
            if o.state in LIVE_STATES:
                with contextlib.suppress(Exception):  # one try only; an unknown outcome is never retried
                    send(o.intent)

    def _halted_status(self, now: datetime, cause: CauseTag = "startup_read_failed") -> None:
        status = dataclasses.replace(self._status(now, [], {}, self.ledger.view()),
                                     trading_state=TradingState.HALTED, cause=cause)
        self.store.append(StoreEvent(kind="status", at=now, data=status_data(status)))

    def apply_requests(self, now: datetime) -> list[StateChange]:
        """R104 (apply_request_events): stop -> block-then-sweep (R39); rearm -> the gate's rules (R38). Returns the
        state changes the tick still has to record (the stop sends its own record, R39)."""

        def stop(cause: CauseTag, detail: str, who: Who, extra: Sequence[StoreEvent]) -> None:
            self.stop(cause, detail, who, now, extra)

        return apply_request_events(self.store, self.risk, now, stop, self._rearm)

    def _rearm(self, e: StoreEvent, now: datetime, applied: Callable[[str], StoreEvent]) -> StateChange | None:
        """R38 with the agent's inputs: the preflight report, the loss rebuilt now, the venue's own open intents."""
        refused = self._venue_refusal()
        if refused:  # the flag lives until a restart; a rearm cannot clear it
            self.store.append(applied(f"refused: venue refused ({refused}); restart the agent"))
            return None
        portfolio = self.read.get_portfolio(self.rt.evm_address or "")
        try:
            if not portfolio.read_ok:
                raise RearmRefused("own orders unknown: the portfolio read failed")
            return self.risk.rearm(str(e.data.get("ack") or e.data.get("request_id")), self.preflight(),
                                   self.risk.loss_view(self.prices, now), len(portfolio.open_intents), now,
                                   [applied("applied")], req_seq=_seq(e),
                                   pnl_micros=self.risk.pnl_micros(self.prices, now))
        except RearmRefused as x:
            self.store.append(applied(f"refused: {x}"))
            return None

    def stop(self, cause: CauseTag, detail: str, who: Who = "gate",
             now: datetime | None = None, extra: Sequence[StoreEvent] = ()) -> int:
        """R39 block-then-sweep (executor.stop). Returns the own resting count left."""
        return executor_mod.stop(self.risk, self.read, self.ex, self._record_state, self.rt.evm_address or "", cause,
                                 detail, who, now or self.clock(), extra)

    def shutdown(self, sweep: bool, reason: str) -> None:
        """R42, R114: the `state` record of the exit, then the sweep (the startup cancel-all, R27). Orders still
        resting after it, or every own order when sweep is False: a `leave_orders` Store event and a `state` record
        with cause leave_orders that lists them. A restart after a clean sweep restores the state from before the
        exit; after leave_orders it comes up HALTED `orders_left_at_exit` and needs a rearm (Q-04a-3 B)."""
        now = self.clock()
        if not sweep:
            self._leave(now, reason)
            return
        change = self.risk.exit_change("shutdown", f"{reason}: sweep own orders", now)
        sender = threading.Thread(target=self._record_state, args=(change,), name="state-record", daemon=True)
        sender.start()
        left = executor_mod.cancel_all_and_wait(self.read, self.ex, self.rt.evm_address or "",
                                                self.policy.gone_after_missed_reads, self.policy.cancel_all_timeout_s)
        self.ex.take_halts()  # the process ends HALTED; nothing more is sent
        sender.join(timeout=self.policy.net_timeout_s)
        if left:
            self._leave(now, f"{reason}: {left} own orders still resting after the sweep")

    def _leave(self, now: datetime, why: str) -> None:
        p = self.read.get_portfolio(self.rt.evm_address or "")
        ids = sorted({str(o.intent) for o in p.open_intents} if p.read_ok
                     else {str(i) for i in self.ledger.cancel_all_ids()})
        ev = StoreEvent("leave_orders", now, {"intents": ids, "reason": why})
        change = self.risk.exit_change("leave_orders", f"{why}; left: {', '.join(ids) or 'none'}", now, [ev])
        self._record_state(change)

    def _record_state(self, change: StateChange) -> None:
        self._submit(change, {"ri": self.ri})

    def stop_loop(self) -> None:
        """Ends run() at the next wait (the SIGTERM and SIGINT handler calls it, R114)."""
        self._stop.set()

    def run(self) -> None:
        """R124: tick every Policy.tick_s until stop_loop(). The schedule runs on the monotonic clock, so a
        wall-clock step (NTP, VM resume) never stretches or skips a wait. Fixed rate: a late tick does not
        cause a burst of catch-up ticks; the schedule restarts from the late tick."""
        next_at = self.mono()
        while not self._stop.is_set():
            if self._startup_halted:
                self._halted_status(self.clock())  # no Prism read, no tick: stay up, HALTED, visible in /status
            else:
                self.tick(self.clock())
            next_at += self.policy.tick_s
            now = self.mono()
            next_at = max(next_at, now)
            if self.wait(next_at - now):
                return

    # --- the tick (spec 7.1) ------------------------------------------------------------------

    def tick(self, now: datetime) -> list[Decision]:
        """One tick. A 403 or 429 from Prism (before, or during this tick) HALTs `venue_refused` and ends it."""
        refused = self._venue_refusal()
        if refused:
            return self._halt_venue_refused(now, refused)
        try:
            decisions = self._tick(now)
        except PrismReadError:
            refused = self._venue_refusal()
            if not refused:
                raise
            return self._halt_venue_refused(now, refused)
        refused = self._venue_refusal()
        if refused:
            self._halt_venue_refused(now, refused)
        return decisions

    def _tick(self, now: datetime) -> list[Decision]:
        """One tick in the spec 7.1 order (R109). Later tickets replace parts, never this order."""
        changes = self.apply_requests(now)
        markets = self._open_markets(list(self.read.get_markets()), now)
        ids = self._identity(markets, now)
        requests = identity.check.ref_requests([r for m in markets for r in ids[m.market]])
        self.feeds.poll(requests)

        books: dict[MarketId, Book] = {}
        unreadable: dict[MarketId, str] = {}  # Q-06e-1 B: one market's failed book read never ends the tick
        for m in markets:
            try:
                book = self.read.get_book(m.market)
            except PrismReadError as e:
                unreadable[m.market] = str(e)[:BOOK_ERROR_DETAIL_MAX]
                continue  # not read: no miss for its own orders (R22), no tracker observation
            self.tracker.observe(book)
            books[m.market] = book
        portfolio = self.read.get_portfolio(self.rt.evm_address or "")
        if portfolio.read_ok:
            problems = self.ledger.reconcile(books, portfolio, now)
            if problems:  # R18 (Q-02-1): one halt, cause by rank, every problem in the detail
                changes += _some(self.risk.halt(ledger_mod.halt_cause(problems), ledger_mod.halt_detail(problems)))
                for why, what in problems:  # R106: a cancel that does not work is also a breaker trip (R36)
                    if why == "cancel_not_working":
                        changes += _some(self.risk.trip(why, what, now))
        else:
            self.ledger.on_read_failed()
        changes += self.cash_check.step(now, lambda: self.read.get_portfolio(self.rt.evm_address or ""))  # R131
        self.fee_watch.step(now)  # R46
        poll = getattr(self.ex, "poll_step2_waits", None)  # test doubles of the executor have none
        if poll is not None:
            poll()  # ticket 30: step 2 for orders whose on-chain cancel the mirror now shows
        due = self.ledger.due_resends(now)
        if due:
            self.ex.resend_cancels(due)

        fairs: dict[MarketId, FairPrice | None] = {}
        for m in markets:
            quotes = self._quotes(ids[m.market])
            f = pricer_mod.fair_price(m.market, ids[m.market], quotes, self.prices.latest(m.market), now,
                                      self.policy)  # R133: the pricer constants come from the Policy
            if f is not None:
                self.prices.update(f)
            fairs[m.market] = f  # 09 item 1: no finite F this tick -> decide() sees None, never PriceBook.latest

        view = self.ledger.view()
        decisions: list[Decision] = []
        for m in markets:
            if m.market in unreadable:  # a Hold the RiskGate still sees (its exit step runs for live orders)
                decisions.append(self._book_hold(m.market, unreadable[m.market]))
                continue
            decisions += self.strategy.decide(self._market_view(m, ids[m.market], view, now, fairs[m.market]),
                                              self.policy)
        self.risk.start_day(self.prices, now)  # R96: the first tick of a UTC day starts the daily window
        loss = self.risk.loss_view(self.prices, now)  # R96: the RiskGate owns the loss fold
        self._loss_today = loss.daily_usd
        refs = {m.market: [r.ref for r in ids[m.market] if r.ref is not None and r.match in PRICING_MATCHES]
                for m in markets}
        verdict = self.risk.check(decisions, view, self.feeds, loss, now, refs=refs)
        changes += self.risk.take_changes()  # a loss stop, REDUCING or a stale-episode escalation (R31, R32)

        final: list[tuple[Decision, dict[str, str] | None]] = []
        for d in verdict.approved:
            rv: dict[str, str] | None = None
            if d.kind in REVIEWED_KINDS and self.reviewer.needs_review(d, now):
                state, cause = self.risk.state()
                ctx: dict[str, object] = {"fired": list(verdict.fired), "state": state.value, "cause": cause}
                res = self.reviewer.review(d, ctx, now)
                rv = {"v": res.verdict, "c": res.code}
                if res.verdict == "proceed":
                    d = review_mod.recheck(d, self.read, self.feeds, ids.get(d.market, []), self.prices,
                                           self.policy, now)
                else:
                    d = _veto_hold(d, res.code)
            final.append((d, rv))

        # M2b (R6, R114): encode every Decision record BEFORE any send; one that cannot be encoded becomes a Hold
        # with no send and a short fixed-reason record. No encoding exception leaves the tick.
        records: list[tuple[bytes | None, dict[str, object]]] = []
        for i, (d, rv) in enumerate(final):
            extras: dict[str, object] = {"t": now, "ri": self.ri, "rv": rv, **pricer_mod.record_extras(
                ids.get(d.market, []), self.prices.latest(d.market) if d.fair is not None else None)}  # R130
            raw = self._encode(d, extras)
            if raw is None:
                d = _record_error_hold(d)
                final[i] = (d, None)
                extras = {"t": now, "ri": self.ri}
                raw = self._encode(d, extras)
            records.append((raw, extras))

        # R23 (Q-02-4): a market `ready` at tick start ends its Reprice in this tick, whatever the place phase
        # did; an executor exception still clears the tags (outcome `error`) and then propagates.
        ready = {mk: rid for mk, (st, rid) in view.repricing.items() if st == "ready"}
        sent: dict[MarketId, list[SubmitResult]] = {}
        try:
            for d, _ in final:
                if _acting(d):
                    placed = self.ex.apply(d)
                    if d.kind == DecisionKind.REPRICE and d.reprice_phase == "place":
                        sent[d.market] = list(placed)
        except BaseException:
            for mk, rid in ready.items():
                self.ledger.reprice_finished(mk, rid, "error", now)
            raise
        for mk, rid in ready.items():
            self.ledger.reprice_finished(mk, rid, self._reprice_outcome(mk, decisions, final, sent), now)
        for _ in getattr(self.ledger, "take_expired", list)():  # ticket 39: ended at its signed deadline: no problem
            self._emit_note("order expired at its deadline, no fill")
        for line in getattr(self.ex, "take_place_lines", list)():  # ticket 35: why a place was REJECTED
            self._emit_note(line)
        for cause, detail in self.ex.take_halts():  # R13 (gate M1): a failed cancel after a leg error
            changes += _some(self.risk.halt(cause, detail))

        for c in changes:
            self._submit(c, {"ri": self.ri})
        self._tick_lines("begin_tick")
        for (d, _), (raw, extras) in zip(final, records, strict=True):
            sent_d = self.ex.as_sent(d)  # R13: a one-sided quote or a Hold says so, with its code
            if sent_d is not d:  # the record shows what went out; re-encoded (never larger than the checked one)
                raw = self._encode(sent_d, extras) or raw
                d = sent_d
            if raw is not None:
                before = self._last_written_seq
                receipt = self.log.submit(raw, self.policy.net_timeout_s)
                self._emit_line(raw, receipt, before)
                self._note_written(receipt)
            self._last[d.market] = d
        self._tick_lines("end_tick")  # ticket 37: one terminal line per market for this tick

        status = self._status(now, markets, books, self.ledger.view())
        self.store.append(StoreEvent(kind="status", at=now, data=status_data(status)))
        return [d for d, _ in final]

    # --- tick helpers -------------------------------------------------------------------------

    def _reprice_outcome(
        self,
        m: MarketId,
        decided: Sequence[Decision],
        final: Sequence[tuple[Decision, dict[str, str] | None]],
        sent: dict[MarketId, list[SubmitResult]],
    ) -> RepriceOutcome:
        """How the place phase of a `ready` market ended this tick (R23, Q-02-4)."""
        place = next((d for d, _ in final if d.market == m and d.kind == DecisionKind.REPRICE
                      and d.reprice_phase == "place"), None)
        if place is None:
            proposed = any(d.market == m and d.kind == DecisionKind.REPRICE for d in decided)
            in_final = any(d.market == m for d, _ in final)
            return "gate_drop" if proposed and not in_final else "hold"  # incl. a veto Hold
        legs = 0 if place.quote is None else (place.quote.bid is not None) + (place.quote.ask is not None)
        results = sent.get(m, [])
        ok = sum(r.status != "REJECTED" for r in results)
        if legs and ok == legs:
            return "placed"
        if self.risk.state()[0] == TradingState.HALTED:
            return "stopped"  # a stop came between or before the legs (R40)
        if ok:
            return "partial"
        if results:
            return "error"  # every leg sent was rejected
        return "would_cross"  # nothing sent: the executor's pre-send checks held every leg

    def _identity(self, markets: Sequence[PrismMarket], now: datetime) -> dict[MarketId, list[IdentityResult]]:
        """Identity check for new or refreshed markets only (changed text, or older than metadata_refresh)."""
        out: dict[MarketId, list[IdentityResult]] = {}
        refs = None
        for m in markets:
            cached = self._ids.get(m.market)
            if cached is None or cached[0] != m or now - cached[2] >= self.policy.metadata_refresh:
                if refs is None:
                    refs = list(self.feeds.markets())
                results = identity.check.identity_check(m, refs, self.rules, self.store)
                self._ids[m.market] = (m, results, now)
            out[m.market] = self._ids[m.market][1]
        return out

    def _quotes(self, results: Sequence[IdentityResult]) -> list[RefQuote]:
        out: list[RefQuote] = []
        for r in results:
            if r.ref is not None and (q := self.feeds.latest(r.ref)) is not None and q not in out:
                out.append(q)
        return out

    def _market_view(
        self, m: PrismMarket, ids: Sequence[IdentityResult], view: LedgerView, now: datetime, fair: FairPrice | None
    ) -> MarketView:
        own = tuple(o for o in view.orders if o.market == m.market)
        live = frozenset(o.intent for o in own if o.state in LIVE_STATES)
        repricing: RepriceState = "none"
        reprice_id: IntentId | None = None
        if m.market in view.repricing:
            repricing, reprice_id = view.repricing[m.market]
        return MarketView(
            market=m,
            identity=tuple(ids),
            fair=fair,
            repricing=repricing,
            reprice_id=reprice_id,
            own=own,
            inventory=view.inventory.get(m.market, Usd(0.0)),
            foreign=self.tracker.snapshot(m.market, live),
            seed_accounts=frozenset(self.policy.seed_accounts),
            fair_history=self.prices,
            now=now,
            side_resume=self.risk.side_resume(m.market),  # R134(a): the RiskGate owns the resume counter
        )

    def _encode(self, r: RecordFields, extras: dict[str, object]) -> bytes | None:
        """The record bytes, or None when the record cannot be encoded (too large, bad kind, text that is not
        UTF-8, a value json cannot write)."""
        try:
            return encode(r, self.policy_hash_hex, self.uaid, extras)
        except (ValueError, TypeError, UnicodeError):  # RecordTooLarge and UnknownRecordKind are ValueErrors
            return None

    def _submit(self, r: RecordFields, extras: dict[str, object]) -> None:
        raw = self._encode(r, extras)
        if raw is None and isinstance(r, StateChange):  # M2b: a state record still goes out, with a fixed detail
            raw = self._encode(dataclasses.replace(r, detail=RECORD_ERROR_WHY), extras)
        if raw is not None:
            self._note_written(self.log.submit(raw, self.policy.net_timeout_s))

    def _note_written(self, receipt: Any) -> None:
        """Ticket 27: remember the newest sequence a write returned, so a dropped Hold (SUCCESS with the sequence of the
        last written record) is not taken for a new write. Reads the receipt only; never raises; no log call."""
        try:
            if receipt.status == "SUCCESS" and receipt.sequence:
                self._last_written_seq = receipt.sequence
        except Exception:  # noqa: BLE001 - a bookkeeping slip must never touch a tick
            return

    def _emit_line(self, raw: bytes, receipt: Any, before: int | None) -> None:
        """Ticket 27: print one line AFTER the record is written. Catch everything, warn once, never fail a tick.
        It reads only the receipt: no new log call. A Hold the R50 filter dropped returns SUCCESS with the sequence of
        the last written record (any record, not only a printed one). `before` is that newest written sequence as it
        stood before this submit, so the same sequence means nothing new was written."""
        printer = self.line_printer
        if printer is None:
            return
        try:
            seq = receipt.sequence or None
            if receipt.status != "SUCCESS" or (seq is not None and seq == before):
                return
            printer(raw, seq)  # a SUCCESS write with no sequence prints "HCS seq ?" (LIVE); never a guessed number
        except Exception as e:  # noqa: BLE001 - a print must never change a tick (a closed stdout included)
            if not self._print_warned:
                self._print_warned = True
                _LOG.warning("terminal line not printed (%s); the agent goes on", type(e).__name__)
            if isinstance(e, (OSError, ValueError)):  # closed or broken stream: stop trying
                self.line_printer = None

    def _tick_lines(self, method: str) -> None:
        """Ticket 37: tell a printer that groups a tick's lines per market when the tick's records begin and end. Same
        guard as every print: catch everything, warn once, never fail a tick."""
        fn = getattr(self.line_printer, method, None)
        if fn is None:
            return
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - a print must never change a tick
            if not self._print_warned:
                self._print_warned = True
                _LOG.warning("terminal line not printed (%s); the agent goes on", type(e).__name__)
            if isinstance(e, (OSError, ValueError)):
                self.line_printer = None

    def _emit_note(self, text: str) -> None:
        """Ticket 35: one plain line (no record) through the same guarded printer; a printer without `note` skips it."""
        note = getattr(self.line_printer, "note", None)
        if note is None:
            return
        try:
            note(text)
        except Exception as e:  # noqa: BLE001 - a print must never change a tick (a closed stdout included)
            if not self._print_warned:
                self._print_warned = True
                _LOG.warning("terminal line not printed (%s); the agent goes on", type(e).__name__)
            if isinstance(e, (OSError, ValueError)):
                self.line_printer = None

    def _status(
        self, now: datetime, markets: Sequence[PrismMarket], books: dict[MarketId, Book], view: LedgerView
    ) -> Status:
        state, cause = self.risk.state()
        pulled = self.risk.stale_markets()
        live = [o for o in view.orders if o.state in LIVE_STATES]
        rows = []
        for m in markets:
            mine = [o for o in live if o.market == m.market]
            own_ids = {o.intent for o in mine}
            book = books.get(m.market) or Book(market=m.market, orders=(), read_at=now)  # unreadable this tick
            last = self._last.get(m.market)
            f = self.prices.latest(m.market)
            rows.append(
                MarketStatus(
                    market=m.market,
                    title=m.title,
                    last_kind=last.kind if last else None,
                    last_code=last.code if last else None,
                    fair=f.fair if f else None,
                    u=f.u if f else None,
                    our_bid=_best(o.price for o in mine if o.side == "BUY_YES"),
                    our_ask=_best((_yes(o.price) for o in mine if o.side == "BUY_NO"), low=True),
                    best_bid=_best(o.price for o in book.orders if o.side == "BUY_YES"),
                    best_ask=_best((_yes(o.price) for o in book.orders if o.side == "BUY_NO"), low=True),
                    foreign=tuple(
                        (o.price if o.side == "BUY_YES" else _yes(o.price),
                         exposure_usd(o.remaining, o.side, yes_price_of(o.side, o.price)),  # USD (R129)
                         o.owner in self.policy.seed_accounts)
                        for o in book.orders
                        if o.intent not in own_ids
                    ),
                    pulled=m.market in pulled,
                )
            )
        return Status(
            run_id=self.run_id,
            ri=self.ri,
            uaid=self.uaid,
            at=now,
            markets=tuple(rows),
            policy_hash=self.policy_hash_hex,
            mode=self.policy.mode,
            trading_state=state,
            cause=cause,
            breaker_trips=self.risk.breaker_trips(),
            capital_used_usd=view.exposure(),
            capital_cap_usd=self.policy.capital_cap_usd,
            open_orders=len(live),
            last_hcs_sequence=self.log.last_sequence(),
            llm_spent_usd=self.rules.spend.spent(),
            config_seq=self.config_seq,
            identity_seq=self.identity_seq,
            source_ages_s=self.feeds.source_ages(now),
            loss_today_usd=self._loss_today,
            books=books_status(books),
            ref_prices=self.feeds.ref_prices(),
            holding_usd=holding_status(view, [m.market for m in markets]),
        )


def book_levels(book: Book, n: int = BOOK_LEVELS) -> dict[str, Any] | None:
    """The top `n` levels per side of a book the tick already read, as [YES cents, USD at risk] (R129), best first, with
    its read time. Bids are BUY_YES; asks are BUY_NO shown at the YES price 1 - p. A display value: a book it cannot
    read gives None, never an exception."""
    try:
        sides: dict[str, dict[float, float]] = {"bids": {}, "asks": {}}
        for o in book.orders:
            yes = o.price if o.side == "BUY_YES" else _yes(o.price)
            lv = sides["bids" if o.side == "BUY_YES" else "asks"]
            c = round(yes / 10_000, 2)
            lv[c] = lv.get(c, 0.0) + float(exposure_usd(o.remaining, o.side, yes))
        return {
            "bids": [[c, round(u, 2)] for c, u in sorted(sides["bids"].items(), reverse=True)[:n]],
            "asks": [[c, round(u, 2)] for c, u in sorted(sides["asks"].items())[:n]],
            "read_at": iso_utc(book.read_at),
        }
    except (TypeError, ValueError, AttributeError, ArithmeticError):
        return None


def books_status(books: dict[MarketId, Book]) -> dict[str, dict[str, Any]]:
    """/status `books`: the markets whose book the tick read, one `book_levels` entry each (a market it cannot show is left out)."""
    out: dict[str, dict[str, Any]] = {}
    for market, book in books.items():
        entry = book_levels(book)
        if entry is not None:
            out[str(market)] = entry
    return out


HOLDING_MAX_MARKETS = 40  # a status entry is about 50 bytes, so 40 markets stay near 2 KB


def holding_status(view: LedgerView, open_markets: Sequence[MarketId]) -> dict[str, float]:
    """/status `holding_usd` (ticket 32): per market, the R129 exposure the ledger view already holds, in USD (the
    same basis as `capital_used_usd`: |position| + the cost of live resting shares), rounded to cents. The open
    markets plus any market with a position or an order; at most HOLDING_MAX_MARKETS, the largest holdings first. A
    display value: any error gives {}, never an exception."""
    try:
        ids = {*open_markets, *view.inventory, *(o.market for o in view.orders)}
        held = {str(m): round(float(view.exposure(m)), 2) for m in ids}
        top = sorted(held.items(), key=lambda kv: (-kv[1], kv[0]))[:HOLDING_MAX_MARKETS]
        return dict(top)
    except Exception:  # noqa: BLE001 - a display field never stops a tick
        return {}


def _acting(d: Decision) -> bool:
    """The executor acts on Quote, Reprice, Pull, Take, and on a Refuse or Hold that carries cancels (R134)."""
    return d.kind in ACTING_KINDS or d.reprice_phase == "cancel"


def apply_request_events(
    store: Store,
    risk: RiskGate,
    now: datetime,
    stop: Callable[[CauseTag, str, Who, Sequence[StoreEvent]], None],
    rearm: Callable[[StoreEvent, datetime, Callable[[str], StoreEvent]], StateChange | None],
) -> list[StateChange]:
    """R104: the unapplied stop and rearm requests (no `request_applied` with their request_id), in Store sequence
    across both kinds (StoreEvent.seq; never by `at`, whose clocks differ per writer, Q-04a-1 B). Each effect and its `request_applied` go in one Store
    transaction (the `extra` of stop and the applied event rearm writes); a crash between them writes neither, so the
    request is applied on the next tick.
    - stop: before the rearm_request of the last applied rearm (rearm.req_seq, risk.rearm_bound) -> applied, no
      effect (R40); already HALTED -> applied, no second stop; else stop(...) with the request_applied event.
    - rearm: before any stop_request in the Store -> applied and refused; else rearm(...) (it writes its own
      result). After an applied rearm the requests are read again, so a stop written while the rearm ran (its seq is
      above the rearm_request's) is applied in the same call: an operator stop is never lost (gate 4a H1)."""
    changes: list[StateChange] = []
    while True:  # after an applied rearm the Store is read again: a stop written meanwhile is applied right after it
        done = {str(e.data.get("request_id")) for e in store.events("request_applied")}
        stops = list(store.events("stop_request"))
        bound = risk_mod.rearm_bound(store)
        newest_stop = max((_seq(e) for e in stops), default=None)
        todo = sorted((e for e in [*stops, *store.events("rearm_request")]
                       if str(e.data.get("request_id")) not in done), key=_seq)
        if not todo:
            return changes
        for e in todo:
            rid = str(e.data.get("request_id"))

            def applied(result: str, rid: str = rid, kind: str = e.kind) -> StoreEvent:
                return StoreEvent("request_applied", now, {"request_id": rid, "request": kind, "result": result})

            if e.kind == "stop_request":
                if bound is not None and _seq(e) < bound:
                    store.append(applied("ignored: older than the last rearm"))
                elif risk.state()[0] == TradingState.HALTED:
                    store.append(applied("already HALTED: no second stop"))
                else:
                    cause, who = STOP_SOURCES.get(str(e.data.get("source")), STOP_SOURCES["cli"])
                    why = str(e.data.get("reason") or "stop requested")
                    stop(cause, f"{why} (request {rid})", who, [applied("applied")])
                continue
            if newest_stop is not None and _seq(e) < newest_stop:
                store.append(applied("refused: older than a stop request"))
                continue
            change = rearm(e, now, applied)
            if change is not None:
                changes.append(change)
                break  # gate 4a H1: read the requests again before anything else runs

def _seq(e: StoreEvent) -> int:
    """R104: the Store position. A request read back without one cannot be ordered: fail, never guess by `at`."""
    if e.seq is None:
        raise ValueError(f"Store event {e.kind} has no seq")
    return e.seq


def _some(c: StateChange | None) -> list[StateChange]:
    """A HALT on an already HALTED gate changes nothing and writes no record."""
    return [] if c is None else [c]


def _yes(no_price: Micros) -> Micros:
    """A BUY_NO at p offers YES at 1 - p (Prism short YES = BUY_NO)."""
    return Micros(MICROS_PER_UNIT - no_price)


def _best(prices: Iterable[Micros], low: bool = False) -> Micros | None:
    vals = list(prices)
    if not vals:
        return None
    return min(vals) if low else max(vals)


RECORD_ERROR = "record_error"
RECORD_ERROR_WHY = "record could not be encoded; nothing sent"


def _record_error_hold(d: Decision) -> Decision:
    """M2b: a Decision whose record cannot be encoded becomes a Hold with fixed short fields; nothing is sent."""
    return Decision(d.market, DecisionKind.HOLD, RECORD_ERROR, RECORD_ERROR_WHY, None, None, None, None, None, None,
                    None)


def _veto_hold(d: Decision, code: str) -> Decision:
    """R69: the veto only turns an action into a Hold (no order fields)."""
    return dataclasses.replace(
        d, kind=DecisionKind.HOLD, code="veto_hold", reason=f"veto review held: {code}", quote=None, take=None,
        reprice_id=None, reprice_phase=None,
    )


def _jsonable(v: object) -> object:
    if isinstance(v, datetime):
        return iso_utc(v)
    if isinstance(v, enum.Enum):
        return v.value
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def status_data(s: Status) -> dict[str, object]:
    """The `status` Store event data (R113): Status as JSON values (times ISO UTC, enums as values)."""
    out = _jsonable(dataclasses.asdict(s))
    assert isinstance(out, dict)
    return out


def new_run_id(now: datetime) -> str:
    """R112: UUIDv7 (48-bit Unix ms, version 7, variant 10, random rest)."""
    ms = int(now.timestamp() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | (0x7 << 76) | ((rand >> 62) & 0xFFF) << 64 | (0b10 << 62) | (rand & ((1 << 62) - 1))
    h = f"{value:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def paper_uaid(run_id: str) -> str:
    """R112 (Q-01b-1): the PAPER agent id, one per run; never the HCS-14 `uaid:aid:` form."""
    return f"uaid:paper:{run_id}"


def compute_uaid(account_id: str, network: Literal["mainnet", "testnet"]) -> str:
    """R48: the HCS-14 Agent ID (see hcslog.compute_uaid)."""
    return hcslog_mod.compute_uaid(account_id, network)


def build(rt: RuntimeConfig, secrets: Secrets, commit_policy: bool = False) -> Agent:
    """The one composition root: load the Policy, then every make_* factory, in this file only."""
    p, h = policy_mod.load_policy(rt.policy_path)
    store = store_mod.make_store(rt)
    read, orders, chain, signer, tracker = venue_mod.make_venue(p, rt, secrets)
    feed_hub = feeds.hub.make_feeds(p, rt)
    rules = identity.rules.make_rule_book(p, secrets, store, True)
    veto = llm_mod.make_veto_llm(p, secrets, store)
    reviewer = review_mod.make_reviewer(p, veto, store)
    prices = pricer_mod.make_pricer(p)
    strat = strategy_mod.make_strategy(p)
    ledger = ledger_mod.make_ledger(p, store, DEFAULT_TTL_S if p.mode == "LIVE" else None)  # LIVE orders expire
    risk = risk_mod.make_risk(p, store)
    ex = executor_mod.make_executor(p, orders, read, ledger, store)
    run_id = new_run_id(datetime.now(UTC))
    uaid = compute_uaid(rt.account_id or "", rt.hedera_network) if p.mode == "LIVE" else paper_uaid(run_id)
    log = hcslog_mod.make_record_log(
        p, chain if p.mode == "LIVE" else None, rt.hcs_topic_id, rt.jsonl_path, uaid, ens=rt.ens_name
    )
    return Agent(
        p, h, read, feed_hub, rules, prices, tracker, ledger, strat, risk, reviewer, ex, log, store, chain,
        signer, rt, uaid, run_id,
    )


def preflight_gate(ag: Agent, commit_policy: bool, now: datetime) -> int:
    """R37: run the preflight; any FAIL -> a non-zero exit code. A usable Store that is not `store_missing` first gets
    one HALTED `preflight_fail` state_change (the next start comes up HALTED); store_missing writes nothing. No HCS
    write, no read-only mode. A pass writes the `cash_baseline` once (R100)."""
    r = preflight_mod.preflight(ag.policy, ag.policy_hash_hex, ag.rt.policy_path, ag.chain, ag.log, ag.store,
                                ag.signer, commit_policy, now)
    if r.ok:
        preflight_mod.ensure_baseline(ag.store, ag.chain, now)
        return 0
    failed = [c for c in r.checks if c.result == "FAIL"]
    names = {c.name for c in failed}
    detail = "; ".join(f"{c.name}: {c.detail}" for c in failed)
    if not names & {"store_missing", "store_format"}:
        ag.risk.halt("preflight_fail", detail[:200], now=now)
    print(f"mercatrix agent: preflight FAIL: {detail}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m mercatrix.agent`: env config (R110) and secrets (R83), build, startup, run."""
    from mercatrix.runtime import ConfigMissing, load_runtime
    from mercatrix.secrets import SecretsMissing, load_secrets

    ap = argparse.ArgumentParser(
        prog="python -m mercatrix.agent",
        description="Run the Mercatrix agent: one tick every Policy.tick_s. Config comes from env vars "
        "(POLICY_PATH, STORE_PATH, JSONL_PATH, HEDERA_NETWORK, ...); the mode comes from the Policy file.",
    )
    ap.add_argument("--commit-policy", action="store_true", help="write a new config record for an edited Policy")
    args = ap.parse_args(argv)
    try:
        rt = load_runtime("agent")  # loads and checks the Policy (R127): a bad value raises here
        secrets = load_secrets("agent", rt.mode)
    except (ConfigMissing, SecretsMissing, ValueError) as e:
        # fail closed: nothing was built, no Store, no record log, no network call
        print(f"mercatrix agent: start refused: {e}", file=sys.stderr)
        return 2
    lock = preflight_mod.ProcessLock(rt.store_path + ".lock")  # R43: before the Store, before preflight
    try:
        lock.acquire()
    except preflight_mod.AlreadyRunning as e:
        print(f"mercatrix agent: start refused: {e}", file=sys.stderr)
        return 3
    ag = build(rt, secrets, args.commit_policy)
    ag.line_printer = TermPrinter(sys.stdout, rt.mode != "LIVE", color_enabled(sys.stdout))
    code = preflight_gate(ag, args.commit_policy, datetime.now(UTC))
    if code != 0:
        return code

    def on_signal(signum: int, frame: object) -> None:
        ag.stop_loop()  # R114: the loop ends after the current tick; the sweep runs below, on the main thread

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    ag.startup(args.commit_policy)
    ag.run()
    ag.shutdown(True, "shutdown")
    return 0


if __name__ == "__main__":
    sys.exit(main())
