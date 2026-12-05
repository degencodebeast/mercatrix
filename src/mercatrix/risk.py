"""RiskGate: hard gates outside the strategy. Owner of the Trading state and its cause, the breaker count, the stale
Pull state, the R134 side resume counter and the take limiter. Lane 1, ticket 4a (loss fold, CashLedger: 4b).

Persistence (spec 7.1): every Trading state change is a `state_change` Store event (R34), written BEFORE the memory
changes, so a failed write changes nothing. A restart folds the Store: the state and cause come back (R35, restart
never un-halts), the breaker count is the number of `breaker_trip` events of the current rearm epoch (the number of
`rearm` events), so no fold compares the order of two event kinds. A clean `shutdown` change marks a process exit,
not a new state: the fold restores the state it came from. A `leave_orders` change (own orders left resting at exit)
restarts HALTED with cause `orders_left_at_exit` (Q-04a-3 B); only a rearm with zero own resting leaves it.

check() (R29-R33, R45, R134 a): cancels always pass, in every Trading state (a Reprice cancel phase, a Refuse or
Hold that carries cancels, a Pull). Only new orders are checked: HALTED holds them; a stale reference Pulls only the
markets it prices; then per side the account REDUCING rule, the per-market projected inventory and the cumulative
capital cap. A side that only shrinks |inventory| is exempt from both caps.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from mercatrix import cash as cash_mod
from mercatrix import lossfold
from mercatrix.domain import (
    RESUME_WAIT,
    CashLedger,
    CauseTag,
    Decision,
    DecisionKind,
    GateVerdict,
    LedgerView,
    LossView,
    MarketId,
    OrderState,
    PreflightReport,
    RefKey,
    Side,
    StateChange,
    TradingState,
    Usd,
    usd_micros,
)
from mercatrix.store import StoreEvent

if TYPE_CHECKING:
    from mercatrix.feeds.hub import FeedHub
    from mercatrix.policy import Policy
    from mercatrix.pricer import PriceBook
    from mercatrix.store import Store

Who = Literal["gate", "operator-cli", "stop-endpoint"]  # StateChange.who

# A process exit, not a Trading state: the fold restores the state before it (R42, R114).
EXIT_CAUSES: frozenset[str] = frozenset({"shutdown", "leave_orders"})
STILL_STALE = "still_stale"
STALE_RESUME = "stale_resume_wait"
STALE_PULL = "stale_reference"
BOOK_UNAVAILABLE = "book_unavailable"  # Hold code of the agent for a market whose book read failed (Q-06e-1/2)
HOUR = timedelta(hours=1)
CANCELABLE = frozenset({OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT, OrderState.OPEN, OrderState.PARTIAL})


class RearmRefused(Exception):
    """rearm() refused: the state stays HALTED (R38)."""


def is_new_order(d: Decision) -> bool:
    """A Decision that may put a new order on the book. Everything else only cancels or records."""
    if d.kind in (DecisionKind.QUOTE, DecisionKind.TAKE):
        return True
    return d.kind == DecisionKind.REPRICE and d.reprice_phase != "cancel"


def is_r134_cancel(d: Decision) -> bool:
    """R134: the strategy's exit step cancel, carried by a Refuse or a Hold."""
    return d.kind in (DecisionKind.REFUSE, DecisionKind.HOLD) and d.reprice_phase == "cancel"


def _hold(d: Decision, code: str, why: str) -> Decision:
    return dataclasses.replace(d, kind=DecisionKind.HOLD, code=code, reason=f"{d.reason}; gate: {why}", quote=None,
                               take=None, reprice_id=None, reprice_phase=None)


def _gate_decision(market: MarketId, kind: DecisionKind, code: str, why: str) -> Decision:
    return Decision(market, kind, code, why, None, None, None, None, None, None, None)


def _usd(micros: int) -> str:
    return f"USD {micros / 1_000_000:.2f}"


class RiskGate:
    def __init__(self, policy: Policy, store: Store) -> None:
        self.policy = policy
        self.store = store
        self._state = TradingState.ACTIVE
        self._cause: CauseTag | None = None
        self._changes: list[StateChange] = []  # made inside check(); the agent drains them (take_changes)
        self._pulled: dict[MarketId, int] = {}  # stale-Pulled market -> fresh ticks in a row (R31)
        self._book_pulled: set[MarketId] = set()  # the Pulled markets whose book read failed (Q-06e-2)
        self._resume: dict[MarketId, dict[Side, int]] = {}  # R134(a): side -> quotable ticks since its cancel
        self._last_take: dict[MarketId, datetime] = {}
        self._cash_reduce = False  # R131: reduce-only while a cash mismatch or a blind spot stands (no Trading state)
        for e in store.events("state_change"):
            if e.data.get("cz") == "leave_orders":
                self._state, self._cause = TradingState.HALTED, "orders_left_at_exit"
            elif e.data.get("cz") in EXIT_CAUSES:
                self._state = TradingState(str(e.data["fr"]))
                prev = e.data.get("prev_cause")
                self._cause = prev if isinstance(prev, str) else None  # type: ignore[assignment]
            else:
                self._state = TradingState(str(e.data["to"]))
                self._cause = e.data.get("cz")  # type: ignore[assignment]
        self._epoch = sum(1 for _ in store.events("rearm"))
        self._trips = sum(1 for e in store.events("breaker_trip") if e.data.get("epoch") == self._epoch)
        for e in store.events("take"):
            self._last_take[MarketId(str(e.data["market"]))] = e.at

    # --- reads ----------------------------------------------------------------------------------

    def loss_view(self, prices: PriceBook, now: datetime) -> LossView:
        """Session and daily loss, folded from the fills in the Store (R96, lossfold). The tick and rearm both take
        the loss from here; no caller passes fills or PnL."""
        return lossfold.loss_view(self.store, self.policy, prices, now)

    def pnl_micros(self, prices: PriceBook, now: datetime) -> int:
        """L, the R96 total (realized + open marked at F, fees in), in micro-USD: the start value of a loss window."""
        return lossfold.pnl_micros(self.store, self.policy, prices, now)

    def start_day(self, prices: PriceBook, now: datetime) -> bool:
        """The first tick at or after 00:00 UTC starts the daily window: one `loss_day` event with L (gate 04b F1).
        True when it wrote one."""
        day = lossfold.day_text(now)
        if any(e.data.get("day") == day for e in self.store.events("loss_day")):
            return False
        self.store.append(StoreEvent("loss_day", now, {"day": day, "pnl_micros": self.pnl_micros(prices, now)}))
        return True

    def state(self) -> tuple[TradingState, CauseTag | None]:
        return self._state, self._cause

    def breaker_trips(self) -> int:
        """Trips since the last rearm (R36)."""
        return self._trips

    def stale_markets(self) -> frozenset[MarketId]:
        return frozenset(self._pulled)

    def side_resume(self, market: MarketId) -> dict[Side, int]:
        """R134(a), Q-09-6 A: per side, quotable ticks in a row since the last R134 cancel (missing = none)."""
        return dict(self._resume.get(market, {}))

    def reduce_only(self, market: MarketId, ledger: LedgerView) -> bool:
        """Only orders that shrink |inventory| may go out: the account is REDUCING, or the market is at its cap."""
        cap = usd_micros(self.policy.max_inventory_usd_per_market)
        return self._state == TradingState.REDUCING or self._cash_reduce or abs(usd_micros(ledger.inventory.get(market, Usd(0.0)))) >= cap

    def set_cash_reduce(self, on: bool) -> None:
        """R131: reduce-only on or off for the periodic cash check. Not a Trading state: it clears by itself."""
        self._cash_reduce = on

    def take_changes(self) -> list[StateChange]:
        """State changes check() made (loss stop, REDUCING, stale-episode breaker escalation); drained once."""
        out, self._changes = self._changes, []
        return out

    # --- state changes ----------------------------------------------------------------------------

    def _write(self, new: TradingState, cause: CauseTag, who: Who, detail: str, now: datetime | None,
               extra: Sequence[StoreEvent] = (), prev_cause: CauseTag | None = None) -> StateChange:
        at = now or datetime.now(UTC)
        change = StateChange(self._state, new, cause, who, detail, at)
        data: dict[str, object] = {"fr": change.old.value, "to": new.value, "cz": cause, "who": who,
                                   "detail": detail}
        if prev_cause is not None:
            data["prev_cause"] = prev_cause
        self.store.append_many([StoreEvent("state_change", at, data), *extra])  # durable first (R34, R39)
        if cause not in EXIT_CAUSES:
            self._state, self._cause = new, cause
        else:
            self._state = TradingState.HALTED  # this process sends nothing more; the Store keeps the old state
        return change

    def halt(self, cause: CauseTag, detail: str, who: Who = "gate", now: datetime | None = None,
             extra: Sequence[StoreEvent] = ()) -> StateChange | None:
        """HALTED, persisted with `extra` in one transaction. Already HALTED: nothing is written, returns None (the
        first cause stays; R104: no second stop)."""
        if self._state == TradingState.HALTED:
            if extra:
                self.store.append_many(list(extra))
            return None
        return self._write(TradingState.HALTED, cause, who, detail, now, extra)

    def trip(self, cause: CauseTag, detail: str, now: datetime | None = None) -> StateChange | None:
        """R36: one breaker trip (a `breaker_trip` event of this rearm epoch); the Nth trip HALTs
        `breaker_escalation` in the same transaction. Returns the HALT, or None."""
        at = now or datetime.now(UTC)
        n = self._trips + 1
        trip = StoreEvent("breaker_trip", at, {"cause": cause, "detail": detail, "epoch": self._epoch, "n": n})
        if n >= self.policy.breaker_trips_to_halt and self._state != TradingState.HALTED:
            change = self._write(TradingState.HALTED, "breaker_escalation",
                                 "gate", f"{n} breaker trips; last: {cause}: {detail}", at, [trip])
        else:
            self.store.append(trip)
            change = None
        self._trips = n
        return change

    def exit_change(self, cause: CauseTag, detail: str, now: datetime | None = None,
                    extra: Sequence[StoreEvent] = ()) -> StateChange:
        """R42, R114: the `state` record of a process exit (cause shutdown or leave_orders). Always written, also when
        HALTED. A restart after `shutdown` restores the state before it (never un-halts); after `leave_orders` it comes
        up HALTED `orders_left_at_exit` (Q-04a-3 B)."""
        return self._write(TradingState.HALTED, cause, "gate", detail, now, extra, prev_cause=self._cause)

    def rearm(self, operator_ack: str, pre: PreflightReport, loss: LossView, own_resting: int,
              now: datetime | None = None, extra: Sequence[StoreEvent] = (), req_seq: int | None = None,
              pnl_micros: int | None = None) -> StateChange:
        """R38 base rules (ticket 4b adds the runtime-halt-only rule and the loss rebuild): only from HALTED, only with
        a passing preflight, zero own resting orders and the DAILY loss under its stop (gate 04b F2: the old session's loss
        never blocks; the rearm starts a new session window from `pnl_micros`, L now). The `rearm` event starts a new
        breaker epoch and records `req_seq`, the Store seq of the rearm_request it applies: only a stop_request above
        it is older than this rearm (rearm_bound). Raises RearmRefused; nothing is written then."""
        if self._state != TradingState.HALTED:
            raise RearmRefused(f"state is {self._state.value}, not HALTED")
        if self._cause == "store_missing":
            raise RearmRefused("store_missing is not a runtime halt: restore the Store or start a new topic (README)")
        if not pre.ok:
            raise RearmRefused("preflight failed: " + ", ".join(c.name for c in pre.checks if c.result == "FAIL"))
        if own_resting > 0:
            raise RearmRefused(f"{own_resting} own orders still resting")
        if usd_micros(loss.daily_usd) >= usd_micros(self.policy.daily_loss_stop_usd):
            raise RearmRefused("daily loss at its stop")
        at = now or datetime.now(UTC)
        data: dict[str, object] = {"ack": operator_ack[:120], "epoch": self._epoch + 1}
        if req_seq is not None:
            data["req_seq"] = req_seq
        if pnl_micros is not None:
            data["pnl_micros"] = pnl_micros
        rearm = StoreEvent("rearm", at, data)
        change = self._write(TradingState.ACTIVE, "rearm", "operator-cli", f"rearm: {operator_ack}"[:200], at,
                             [rearm, *extra])
        self._epoch += 1
        self._trips = 0
        self._cash_reduce = False
        return change

    def record_take(self, market: MarketId, now: datetime) -> None:
        self.store.append(StoreEvent("take", now, {"market": market}))
        self._last_take[market] = now

    def _loss_cause(self, loss: LossView) -> CauseTag | None:
        if usd_micros(loss.daily_usd) >= usd_micros(self.policy.daily_loss_stop_usd):
            return "daily_loss"
        if usd_micros(loss.session_usd) >= usd_micros(self.policy.session_loss_stop_usd):
            return "session_loss"
        return None

    # --- the gate ---------------------------------------------------------------------------------

    def check(
        self,
        decisions: Sequence[Decision],
        ledger: LedgerView,
        feeds: FeedHub,
        loss: LossView,
        now: datetime,
        refs: Mapping[MarketId, Iterable[RefKey]] | None = None,
    ) -> GateVerdict:
        """Approved Decisions, in input order (a dropped side becomes a one-sided quote or a Hold with the gate's
        code), plus the gate's own stale Pulls and Holds. `refs`: per market, the references that price it."""
        fired: list[str] = []
        self._loss(loss, now)
        book_bad = {d.market for d in decisions if d.kind == DecisionKind.HOLD and d.code == BOOK_UNAVAILABLE}
        gate_own = self._stale(refs or {}, ledger, feeds, now, fired, book_bad)
        out: list[Decision] = []
        used = usd_micros(ledger.exposure())
        for d in decisions:
            if d.market in gate_own:
                continue  # a stale-Pulled market: the gate's one decision replaces the strategy's
            if not is_new_order(d):
                out.append(d)  # cancels and records pass in every Trading state
                continue
            d, used = self._new_order(d, ledger, now, used, fired)
            out.append(d)
        out.extend(gate_own.values())
        self._count_resume(out, ledger)
        return GateVerdict(approved=tuple(out), fired=tuple(fired))

    def _loss(self, loss: LossView, now: datetime) -> None:
        if self._state == TradingState.HALTED:
            return
        cause = self._loss_cause(loss)
        if cause is not None:
            limit = self.policy.daily_loss_stop_usd if cause == "daily_loss" else self.policy.session_loss_stop_usd
            change = self.halt(cause, f"loss session USD {loss.session_usd:.2f} daily USD {loss.daily_usd:.2f} "
                                      f">= stop USD {limit:.2f}", now=now)
            if change is not None:
                self._changes.append(change)
            return
        frac = self.policy.reducing_at_session_loss_frac * self.policy.session_loss_stop_usd
        if self._state == TradingState.ACTIVE and usd_micros(loss.session_usd) >= usd_micros(Usd(frac)):
            # R32: REDUCING holds until a stop and a rearm (no way back on a falling mark: no state flapping) [I]
            self._changes.append(self._write(TradingState.REDUCING, "session_loss", "gate",
                                             f"session loss USD {loss.session_usd:.2f} >= USD {frac:.2f}", now))

    def _stale(self, refs: Mapping[MarketId, Iterable[RefKey]], ledger: LedgerView, feeds: FeedHub,
               now: datetime, fired: list[str], book_bad: frozenset[MarketId] | set[MarketId] = frozenset()
               ) -> dict[MarketId, Decision]:
        """R30, R31: a market is stale when any reference that prices it is stale. Entry: one Pull and one
        `stale_episode` event; later stale ticks: Hold `still_stale` (or a Pull again when an own order is still
        cancellable); fresh again: Hold `stale_resume_wait` until stale_resume_ticks fresh ticks in a row.
        Q-06e-2: a market whose book read failed this tick (`book_bad`, the agent's Hold `book_unavailable`) is
        stale the same way, whether or not references price it: the Pull cancels its live orders (the R134 exit
        path), and it resumes after stale_resume_ticks good ticks."""
        out: dict[MarketId, Decision] = {}
        self._book_pulled |= set(book_bad)
        for m in [*refs, *(x for x in self._book_pulled if x not in refs)]:
            keys = list(refs.get(m, ()))
            if not keys and m not in self._book_pulled:
                continue
            stale = [k for k in keys if feeds.is_stale(k, now, self.policy)]
            if stale or m in book_bad:
                what = ", ".join([*(self._stale_text(k, feeds) for k in stale),
                                  *(["book unavailable"] if m in book_bad else [])])
                open_left = any(o.market == m and o.state in CANCELABLE for o in ledger.orders)
                if m not in self._pulled:
                    out[m] = _gate_decision(m, DecisionKind.PULL, STALE_PULL, f"stale reference: {what}")
                    self._episode(m, what, now)
                    fired.append(f"stale_pull:{m}")
                elif open_left:
                    out[m] = _gate_decision(m, DecisionKind.PULL, STALE_PULL, f"stale reference: {what}; "
                                            "an own order is still open")
                else:
                    out[m] = _gate_decision(m, DecisionKind.HOLD, STILL_STALE, f"still stale: {what}")
                self._pulled[m] = 0
            elif m in self._pulled and any(o.market == m and o.state in CANCELABLE for o in ledger.orders):
                # gate 4a M2: fresh again, but the Pull's cancel did not take (REJECTED -> OPEN): Pull again now, so no
                # cancel waits; the fresh count does not move while an own order is still open
                out[m] = _gate_decision(m, DecisionKind.PULL, STALE_PULL, "references fresh; an own order is still "
                                        "open after the Pull")
            elif m in self._pulled:
                n = self._pulled[m] + 1
                if n >= self.policy.stale_resume_ticks:
                    del self._pulled[m]  # resumes this tick: the strategy's decisions go through the gate
                    self._book_pulled.discard(m)
                else:
                    self._pulled[m] = n
                    out[m] = _gate_decision(m, DecisionKind.HOLD, STALE_RESUME,
                                            f"references fresh {n} of {self.policy.stale_resume_ticks} ticks")
        return out

    def _stale_text(self, k: RefKey, feeds: FeedHub) -> str:
        q = feeds.latest(k)
        source = "no quote" if q is None else f"{q.ts_source} time"  # R30: the record says "local time"
        return f"{k.venue}:{k.market} ({source})"

    def _episode(self, m: MarketId, what: str, now: datetime) -> None:
        """R31: a stale Pull is not a trip; stale_pulls_per_hour_trip episodes on one market in one hour are."""
        recent = [e for e in self.store.events("stale_episode", since=now - HOUR) if e.data.get("market") == m]
        since_trip = 0
        for e in recent:
            since_trip = 0 if e.data.get("trip") else since_trip + 1
        trip = since_trip + 1 >= self.policy.stale_pulls_per_hour_trip
        self.store.append(StoreEvent("stale_episode", now, {"market": m, "refs": what, "trip": trip}))
        if trip:
            change = self.trip("stale_reference", f"{since_trip + 1} stale episodes on {m} in one hour", now)
            if change is not None:
                self._changes.append(change)

    def _new_order(self, d: Decision, ledger: LedgerView, now: datetime, used: int, fired: list[str]
                   ) -> tuple[Decision, int]:
        if self._state == TradingState.HALTED:
            fired.append(f"halted:{d.market}")
            return _hold(d, "halted", f"HALTED ({self._cause})"), used
        inv = usd_micros(ledger.inventory.get(d.market, Usd(0.0)))
        cap = usd_micros(self.policy.capital_cap_usd)
        if d.kind == DecisionKind.TAKE:
            # R33: never cross to flatten: no Take while reduce-only (account or market)
            if self.reduce_only(d.market, ledger):
                fired.append(f"reduce_only_take:{d.market}")
                return _hold(d, "reduce_only", "no Take while reduce-only (never cross to flatten)"), used
            last = self._last_take.get(d.market)
            if last is not None and now - last < self.policy.take_per_market_every:
                fired.append(f"take_limit:{d.market}")
                return _hold(d, "take_limit", "one Take per market per take_per_market_every"), used
            size = usd_micros(d.take.size) if d.take is not None else 0
            if used + size > cap:
                fired.append(f"capital_cap:{d.market}")
                return _hold(d, "capital_cap", f"exposure {_usd(used)} + {_usd(size)} > cap {_usd(cap)}"), used
            return d, used + size
        q = d.quote
        if q is None:
            return d, used
        size = usd_micros(q.size)
        per_market = usd_micros(self.policy.max_inventory_usd_per_market)
        keep: dict[str, bool] = {}
        dropped: list[tuple[str, str]] = []
        for name, price, sign in (("bid", q.bid, 1), ("ask", q.ask, -1)):
            if price is None:
                continue
            after = inv + sign * size
            shrinks = abs(after) < abs(inv)  # only reduces |inventory|: exempt from both caps (R45)
            code = None
            if (self._state == TradingState.REDUCING or self._cash_reduce) and not shrinks:
                code, why = "reducing", "account REDUCING: only orders that shrink inventory"
            elif not shrinks and abs(after) > per_market:
                code, why = "inventory_limit", f"projected |inventory| {_usd(abs(after))} > {_usd(per_market)}"
            elif not shrinks and used + size > cap:
                code, why = "capital_cap", f"exposure {_usd(used)} + {_usd(size)} > cap {_usd(cap)}"
            if code is None:
                keep[name] = True
                if not shrinks:
                    used += size
            else:
                dropped.append((code, f"{name} dropped: {why}"))
                fired.append(f"{code}:{d.market}:{name}")
        if not dropped:
            return d, used
        why = "; ".join(w for _, w in dropped)
        if not keep:
            return _hold(d, dropped[0][0], why), used
        one = dataclasses.replace(q, bid=q.bid if keep.get("bid") else None, ask=q.ask if keep.get("ask") else None)
        return dataclasses.replace(d, quote=one, code=f"one_sided_{dropped[0][0]}", reason=f"{d.reason}; gate: {why}"
                                   ), used

    def _count_resume(self, approved: Sequence[Decision], ledger: LedgerView) -> None:
        """R134(a), by Decision kind and code only (never the why text): an R134 cancel sets each side with a
        cancellable own order to 0. A quotable tick counts +1 for every counted side of the market: the market
        quotes a side (Quote or Reprice place), or Holds with the shared RESUME_WAIT code (the strategy writes it only
        when every legal side is held back for the wait). Any other tick sets the counts back to 0. A side that
        reaches stale_resume_ticks leaves the map (no recent cancel). [I] A quoting tick also counts a side that is
        illegal this tick (crossed, out of band); that side still needs a legal price to quote, and a new R134 cancel
        resets it."""
        by_market: dict[MarketId, list[Decision]] = {}
        for d in approved:
            by_market.setdefault(d.market, []).append(d)
        for m, ds in by_market.items():
            counts = self._resume.get(m, {})
            if any(is_r134_cancel(d) for d in ds):
                for o in ledger.orders:
                    if o.market == m and o.state in CANCELABLE:
                        counts[o.side] = 0
                if counts:
                    self._resume[m] = counts
                continue
            if not counts:
                continue
            quotable = any(
                (d.kind == DecisionKind.HOLD and d.code == RESUME_WAIT)
                or (is_new_order(d) and d.quote is not None)
                for d in ds
            )
            for side in list(counts):
                counts[side] = counts[side] + 1 if quotable else 0
                if counts[side] >= self.policy.stale_resume_ticks:
                    del counts[side]
            if counts:
                self._resume[m] = counts
            else:
                self._resume.pop(m, None)


def rearm_bound(store: Store) -> int | None:
    """R104, R40 (gate 4a H1): the Store seq a stop_request must be above to count after the last applied rearm: the
    seq of that rearm's rearm_request (`req_seq`), never the seq of the `rearm` event itself, because a stop written
    while the rearm ran lies between the two. A rearm event without req_seq (none, or written by hand) uses its own
    seq. None: no rearm yet."""
    bounds: list[int] = []
    for e in store.events("rearm"):
        r = e.data.get("req_seq")
        if isinstance(r, int) and not isinstance(r, bool):
            bounds.append(r)
        elif e.seq is not None:
            bounds.append(e.seq)
    return max(bounds, default=None)


def stop_pending(store: Store) -> bool:
    """R40: a `stop_request` above the last applied rearm's bound (rearm_bound), by Store seq, never by `at`
    (Q-04a-1 B). The executor asks this before EACH send, so a stop written between two legs blocks the second leg,
    and a stop written while a rearm ran still blocks. A stop without a seq counts (fail closed)."""
    stops = list(store.events("stop_request"))
    if not stops:
        return False
    bound = rearm_bound(store)
    if bound is None or any(e.seq is None for e in stops):
        return True
    return max(e.seq or 0 for e in stops) > bound


def cash_ledger(store: Store) -> CashLedger | None:
    """None before the first cash_baseline (first start). R100: the fold lives in `cash`."""
    return cash_mod.cash_ledger(store)


def make_risk(p: Policy, store: Store) -> RiskGate:
    return RiskGate(p, store)

