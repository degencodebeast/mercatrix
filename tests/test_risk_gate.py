"""Ticket 4a: the RiskGate (R29-R36, R45, R134 a). Gate-level tests over a temp Store and a fake FeedHub; the
through-the-tick tests live in test_tick_risk.py."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mercatrix.domain import (
    RESUME_WAIT,
    Decision,
    DecisionKind,
    IntentId,
    LedgerView,
    LossView,
    MarketId,
    Micros,
    OrderState,
    OwnOrder,
    PreflightCheck,
    PreflightReport,
    Prob,
    QuotePair,
    RefKey,
    RefQuote,
    Shares,
    Side,
    StalenessProof,
    TakeOrder,
    TradingState,
    Usd,
    usd_micros,
)
from mercatrix.policy import Policy
from mercatrix.risk import RearmRefused, RiskGate, is_new_order
from mercatrix.store import SqliteStore, StoreEvent

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
BTC = MarketId("m-btc")
HBAR = MarketId("m-hbar")
DERIBIT = RefKey("deribit", "BTC-18DEC26", "60000")
CHAINLINK = RefKey("price_model:HBAR", "HBAR", "0.30")
P = Policy(mode="PAPER")
ZERO = LossView(Usd(0.0), Usd(0.0), NOW)
PASS = PreflightReport((PreflightCheck("all", "PASS", ""),), True)


class FakeFeeds:
    """is_stale and latest only: the two FeedHub calls the gate makes."""

    def __init__(self, stale: Sequence[RefKey] = (), source: str = "venue") -> None:
        self.stale = set(stale)
        self.source = source

    def is_stale(self, key: RefKey, now: datetime, p: Policy) -> bool:
        return key in self.stale

    def latest(self, key: RefKey) -> RefQuote:
        return RefQuote(key, Prob(0.5), Usd(10.0), NOW, NOW if self.source == "venue" else None,
                        self.source)  # type: ignore[arg-type]


def gate(tmp_path: Path, **policy: object) -> RiskGate:
    return RiskGate(Policy(mode="PAPER", **policy), SqliteStore(str(tmp_path / "s.db")))  # type: ignore[arg-type]


def quote(m: MarketId, bid: int | None = 400_000, ask: int | None = 600_000, size: float = 1.0) -> Decision:
    return Decision(m, DecisionKind.QUOTE, "quote", "F 50c", None, None, Prob(0.5), Prob(0.05), Prob(0.02),
                    QuotePair(Micros(bid) if bid else None, Micros(ask) if ask else None, Usd(size)), None)


def take(m: MarketId, side: Side = "BUY_NO") -> Decision:
    sp = StalenessProof(NOW, "uuid7", timedelta(hours=1), Prob(0.5), Prob(0.6), Micros(450_000), "proven", Usd(0.1))
    return Decision(m, DecisionKind.TAKE, "take", "stale order", None, None, Prob(0.6), Prob(0.05), None, None,
                    TakeOrder(IntentId("t-1"), side, Micros(450_000), Usd(1.0), sp))


def cancels(m: MarketId) -> list[Decision]:
    """Every kind of cancel the gate sees: Reprice cancel phase, R134 Refuse and Hold with cancels, a Pull."""
    rc = Decision(m, DecisionKind.REPRICE, "reprice_cancel", "F moved", None, None, Prob(0.5), None, None, None,
                  None, IntentId("i-1"), "cancel")
    refuse = Decision(m, DecisionKind.REFUSE, "no_usable_reference", "no F; cancelled bid 40c", "c", None, None,
                      None, None, None, None, IntentId("i-1"), "cancel")
    hold = Decision(m, DecisionKind.HOLD, "live_order_cancel", "cancelled ask 60c", None, None, None, None, None,
                    None, None, IntentId("i-1"), "cancel")
    pull = Decision(m, DecisionKind.PULL, "pull", "pull", None, None, None, None, None, None, None)
    return [rc, refuse, hold, pull]


def own(intent: str, m: MarketId, side: Side = "BUY_YES", state: OrderState = OrderState.OPEN,
        shares: int = 2_500_000, price: int = 400_000) -> OwnOrder:
    return OwnOrder(IntentId(intent), None, m, side, Micros(price), Shares(shares), Shares(0), state, 0, NOW, NOW,
                    None, None, Prob(0.5), None, 0)


def view(inv: dict[MarketId, float] | None = None, orders: Sequence[OwnOrder] = ()) -> LedgerView:
    return LedgerView(tuple(orders), {m: Usd(v) for m, v in (inv or {}).items()}, {})


def check(g: RiskGate, ds: Sequence[Decision], led: LedgerView | None = None, feeds: FakeFeeds | None = None,
          loss: LossView = ZERO, now: datetime = NOW, refs: dict[MarketId, list[RefKey]] | None = None
          ) -> list[Decision]:
    v = g.check(ds, led or view(), feeds or FakeFeeds(), loss, now, refs=refs)  # type: ignore[arg-type]
    return list(v.approved)


def exposure_of(ds: Sequence[Decision]) -> int:
    """USD micros the approved new orders would add (each quote leg, each Take)."""
    total = 0
    for d in ds:
        if d.quote is not None and is_new_order(d):
            total += usd_micros(d.quote.size) * ((d.quote.bid is not None) + (d.quote.ask is not None))
        if d.take is not None and d.kind == DecisionKind.TAKE:
            total += usd_micros(d.take.size)
    return total


# --- cancels (controller item, 09 round 2) ----------------------------------------------------------------------


def test_risk_gate_never_blocks_cancel(tmp_path: Path) -> None:
    """Every cancel passes unchanged in ACTIVE, REDUCING, HALTED and on a market with no other decision."""
    g = gate(tmp_path)
    assert check(g, cancels(BTC)) == cancels(BTC)  # ACTIVE
    check(g, [], loss=LossView(Usd(1.0), Usd(1.0), NOW))  # session loss 50% of USD 2 -> REDUCING
    assert g.state()[0] == TradingState.REDUCING
    assert check(g, cancels(BTC)) == cancels(BTC)
    g.halt("operator_stop", "test", now=NOW)
    assert g.state()[0] == TradingState.HALTED
    assert check(g, cancels(BTC)) == cancels(BTC)
    # a new order is held while HALTED, the cancels around it still pass
    out = check(g, [quote(BTC), *cancels(HBAR)])
    assert out[0].kind == DecisionKind.HOLD and out[0].code == "halted"
    assert out[1:] == cancels(HBAR)


def test_risk_gate_never_blocks_cancel_on_pulled_market(tmp_path: Path) -> None:
    """A stale-Pulled market gets the gate's Pull; its own order cancels are never lost (the Pull cancels all)."""
    g = gate(tmp_path)
    out = check(g, cancels(BTC), feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]})
    assert [d.kind for d in out] == [DecisionKind.PULL]


# --- R29 ----------------------------------------------------------------------------------------------------


def test_gate_is_the_only_puller(tmp_path: Path) -> None:
    """R29 (gate side): the Pull in a tick comes from the gate's stale rule, with the gate's code."""
    g = gate(tmp_path)
    out = check(g, [quote(BTC)], feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]})
    assert [(d.kind, d.code) for d in out] == [(DecisionKind.PULL, "stale_reference")]


# --- R30, R31 stale Pull --------------------------------------------------------------------------------------


def test_deribit_stale_pulls_btc_only(tmp_path: Path) -> None:
    g = gate(tmp_path)
    out = check(g, [quote(BTC), quote(HBAR)], feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT], HBAR: [CHAINLINK]})
    by = {d.market: d for d in out}
    assert by[BTC].kind == DecisionKind.PULL
    assert by[HBAR].kind == DecisionKind.QUOTE
    assert g.state() == (TradingState.ACTIVE, None)
    assert g.stale_markets() == {BTC}
    assert list(g.store.events("state_change")) == []


def test_stale_resume_after_3_ticks(tmp_path: Path) -> None:
    g = gate(tmp_path)
    refs = {BTC: [DERIBIT]}
    seen = [check(g, [quote(BTC)], feeds=FakeFeeds([DERIBIT]), refs=refs, now=NOW)[0].code]
    for i in range(1, 5):
        seen.append(check(g, [quote(BTC)], feeds=FakeFeeds(), refs=refs, now=NOW + timedelta(seconds=10 * i))[0].code)
    # Pull, two fresh ticks held, the third fresh tick quotes again
    assert seen == ["stale_reference", "stale_resume_wait", "stale_resume_wait", "quote", "quote"]
    assert g.stale_markets() == frozenset()


def test_stale_resume_counter_restarts_on_stale(tmp_path: Path) -> None:
    g = gate(tmp_path)
    refs = {BTC: [DERIBIT]}
    feeds = [FakeFeeds([DERIBIT]), FakeFeeds(), FakeFeeds(), FakeFeeds([DERIBIT]), FakeFeeds(), FakeFeeds(),
             FakeFeeds()]
    codes = [check(g, [quote(BTC)], feeds=f, refs=refs, now=NOW + timedelta(seconds=10 * i))[0].code
             for i, f in enumerate(feeds)]
    assert codes == ["stale_reference", "stale_resume_wait", "stale_resume_wait", "still_stale",
                     "stale_resume_wait", "stale_resume_wait", "quote"]


def test_stale_episode_counting(tmp_path: Path) -> None:
    """A 90 s stale block (9 ticks) is one episode with one Pull, then Holds `still_stale`."""
    g = gate(tmp_path)
    kinds = [check(g, [quote(BTC)], feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]},
                   now=NOW + timedelta(seconds=10 * i))[0] for i in range(9)]
    assert [d.kind for d in kinds].count(DecisionKind.PULL) == 1
    assert [d.code for d in kinds[1:]] == ["still_stale"] * 8
    assert len(list(g.store.events("stale_episode"))) == 1
    assert list(g.store.events("breaker_trip")) == []  # a stale Pull is not a trip


def test_still_stale_pulls_again_when_an_order_is_open(tmp_path: Path) -> None:
    """A cancel that came back REJECTED leaves the order OPEN: the next stale tick Pulls again (no new episode)."""
    g = gate(tmp_path)
    check(g, [], feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]})
    out = check(g, [], led=view(orders=[own("i-1", BTC)]), feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]})
    assert out[0].kind == DecisionKind.PULL
    pending = view(orders=[own("i-1", BTC, state=OrderState.PENDING_CANCEL)])
    out = check(g, [], led=pending, feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]})
    assert out[0].code == "still_stale"
    assert len(list(g.store.events("stale_episode"))) == 1


def _episode(g: RiskGate, at: datetime) -> None:
    check(g, [], feeds=FakeFeeds([DERIBIT]), refs={BTC: [DERIBIT]}, now=at)
    for i in range(1, 4):
        check(g, [], feeds=FakeFeeds(), refs={BTC: [DERIBIT]}, now=at + timedelta(seconds=10 * i))


def test_three_stale_episodes_one_trip(tmp_path: Path) -> None:
    g = gate(tmp_path)
    for k in range(3):
        _episode(g, NOW + timedelta(minutes=10 * k))
    trips = list(g.store.events("breaker_trip"))
    assert len(trips) == 1 and trips[0].data["cause"] == "stale_reference"
    assert g.breaker_trips() == 1
    assert g.state()[0] == TradingState.ACTIVE
    _episode(g, NOW + timedelta(minutes=35))  # a 4th episode starts a new count of 3
    assert g.breaker_trips() == 1


def test_stale_episodes_over_an_hour_no_trip(tmp_path: Path) -> None:
    g = gate(tmp_path)
    for k in range(3):
        _episode(g, NOW + timedelta(minutes=40 * k))
    assert g.breaker_trips() == 0


def test_all_feeds_stale_stays_active(tmp_path: Path) -> None:
    g = gate(tmp_path)
    out = check(g, [quote(BTC), quote(HBAR)], feeds=FakeFeeds([DERIBIT, CHAINLINK]),
                refs={BTC: [DERIBIT], HBAR: [CHAINLINK]})
    assert sorted((d.market, d.kind) for d in out) == [(BTC, DecisionKind.PULL), (HBAR, DecisionKind.PULL)]
    assert g.state() == (TradingState.ACTIVE, None)
    assert g.take_changes() == []


def test_local_ts_staleness(tmp_path: Path) -> None:
    """R30 at the gate: a stale local-time reference Pulls, and the Pull record says "local time"."""
    g = gate(tmp_path)
    out = check(g, [quote(HBAR)], feeds=FakeFeeds([CHAINLINK], source="local"), refs={HBAR: [CHAINLINK]})
    assert out[0].kind == DecisionKind.PULL and "local time" in out[0].reason


# --- R32, R33, R45 money rules -----------------------------------------------------------------------------


def test_projected_inventory_drops_side(tmp_path: Path) -> None:
    """USD 0.40 long after a partial fill: a new USD 1 bid would make |inventory| 1.40 > 1 and is dropped; the ask
    that reduces it passes. No state change, no `state` record."""
    g = gate(tmp_path)
    (d,) = check(g, [quote(BTC)], led=view({BTC: 0.40}))
    assert d.kind == DecisionKind.QUOTE and d.quote is not None
    assert (d.quote.bid, d.quote.ask) == (None, 600_000)
    assert d.code == "one_sided_inventory_limit"
    assert g.state() == (TradingState.ACTIVE, None)
    assert list(g.store.events("state_change")) == []


def test_market_reduce_only_is_local(tmp_path: Path) -> None:
    """One market at its USD 1 cap only shrinks; the other market quotes both sides; the account stays ACTIVE."""
    g = gate(tmp_path)
    led = view({BTC: 1.0})
    out = check(g, [quote(BTC), quote(HBAR)], led=led)
    by = {d.market: d for d in out}
    assert g.reduce_only(BTC, led) and not g.reduce_only(HBAR, led)
    assert by[BTC].quote is not None and (by[BTC].quote.bid, by[BTC].quote.ask) == (None, 600_000)
    assert by[HBAR].quote is not None and (by[HBAR].quote.bid, by[HBAR].quote.ask) == (400_000, 600_000)
    assert g.state()[0] == TradingState.ACTIVE and g.take_changes() == []


def test_reducing_only_shrinks(tmp_path: Path) -> None:
    g = gate(tmp_path)
    check(g, [], loss=LossView(Usd(1.0), Usd(1.0), NOW))
    (change,) = g.take_changes()
    assert (change.old, change.new, change.cause) == (TradingState.ACTIVE, TradingState.REDUCING, "session_loss")
    out = check(g, [quote(BTC), quote(HBAR, size=1.0)], led=view({BTC: -1.0}), loss=LossView(Usd(1.0), Usd(1.0), NOW))
    by = {d.market: d for d in out}
    assert by[BTC].quote is not None and (by[BTC].quote.bid, by[BTC].quote.ask) == (400_000, None)  # short: bid shrinks
    assert (by[HBAR].kind, by[HBAR].code) == (DecisionKind.HOLD, "reducing")  # flat: nothing shrinks
    assert g.state()[0] == TradingState.REDUCING


def test_reduce_only_never_crosses(tmp_path: Path) -> None:
    """R33: reduce-only quotes passively; a Take (crossing) is held while reduce-only, account or market."""
    g = gate(tmp_path)
    (d,) = check(g, [take(BTC)], led=view({BTC: 1.0}))  # market at its cap
    assert (d.kind, d.code, d.take) == (DecisionKind.HOLD, "reduce_only", None)
    (d,) = check(g, [take(HBAR)], led=view({BTC: 1.0}))  # another market: the Take passes the gate
    assert d.kind == DecisionKind.TAKE
    check(g, [], loss=LossView(Usd(1.0), Usd(1.0), NOW))
    (d,) = check(g, [take(HBAR, "BUY_YES")], led=view({HBAR: -1.0}))  # account REDUCING: even a reducing Take
    assert (d.kind, d.code) == (DecisionKind.HOLD, "reduce_only")
    assert all(x.kind != DecisionKind.TAKE for x in check(g, [quote(HBAR)], led=view({HBAR: -1.0})))


def test_take_limit_per_market(tmp_path: Path) -> None:
    g = gate(tmp_path)
    g.record_take(BTC, NOW)
    (d,) = check(g, [take(BTC)], now=NOW + timedelta(minutes=59))
    assert d.code == "take_limit"
    (d,) = check(g, [take(BTC)], now=NOW + timedelta(minutes=60))
    assert d.kind == DecisionKind.TAKE
    assert gate(tmp_path)._last_take[BTC] == NOW  # the last Take survives a restart (spec 7.1)


def test_capital_cap_cumulative(tmp_path: Path) -> None:
    """4 markets quoting both sides in one tick: the approved legs never add up past USD 4 (cap counted across the
    whole check, orders approved earlier in the tick count). The 5th leg on is dropped with code capital_cap."""
    g = gate(tmp_path)
    ms = [MarketId(f"m-{i}") for i in range(4)]
    out = check(g, [quote(m) for m in ms])
    assert exposure_of(out) == usd_micros(Usd(4.0))
    assert [d.kind for d in out[2:]] == [DecisionKind.HOLD, DecisionKind.HOLD]
    assert {d.code for d in out[2:]} == {"capital_cap"}


def test_capital_cap_counts_live_and_unknown(tmp_path: Path) -> None:
    """R45: exposure = |position| + live resting (UNKNOWN_SUBMIT included)."""
    g = gate(tmp_path)
    resting = [own("u-1", HBAR, state=OrderState.UNKNOWN_SUBMIT), own("o-1", HBAR, "BUY_NO")]
    out = check(g, [quote(BTC)], led=view({MarketId("m-z"): 1.0}, resting))  # USD 1 + 1 + 1 used
    assert exposure_of(out) == usd_micros(Usd(1.0))
    assert out[0].code == "one_sided_capital_cap"  # two-sided only when cap room exists


def test_reduce_only_exempt_from_cap(tmp_path: Path) -> None:
    """At USD 4 exposure a reducing ask passes; the bid that would add is dropped."""
    g = gate(tmp_path)
    led = view({BTC: 1.0, HBAR: 1.0, MarketId("m-c"): 1.0, MarketId("m-d"): 1.0})
    (d,) = check(g, [quote(BTC)], led=led)
    assert d.quote is not None and (d.quote.bid, d.quote.ask) == (None, 600_000)


SIZES = st.sampled_from([0.5, 1.0, 1.5, 2.0])
INV = st.sampled_from([-1.0, -0.4, 0.0, 0.4, 1.0])


@given(
    quotes=st.lists(st.tuples(st.integers(0, 5), st.booleans(), st.booleans(), SIZES), min_size=1, max_size=8),
    inv=st.dictionaries(st.integers(0, 5), INV, max_size=6),
    loss=st.sampled_from([0.0, 1.0]),
)
def test_gate_money_rules_property(tmp_path_factory: pytest.TempPathFactory,
                                   quotes: list[tuple[int, bool, bool, float]], inv: dict[int, float],
                                   loss: float) -> None:
    """R32, R45 property: over any mix of quotes, the approved new legs that do not shrink |inventory| never push
    exposure past the cap, no approved leg breaks the per-market cap, and REDUCING approves only shrinking legs."""
    g = gate(tmp_path_factory.mktemp("g"))
    led = view({MarketId(f"m-{k}"): v for k, v in inv.items()})
    ds = [quote(MarketId(f"m-{m}"), 400_000 if b else None, 600_000 if a or not b else None, s)
          for m, b, a, s in quotes]
    out = check(g, ds, led=led, loss=LossView(Usd(loss), Usd(loss), NOW))
    assert len(out) == len(ds)
    used = usd_micros(led.exposure())
    cap = usd_micros(P.capital_cap_usd)
    for d in out:
        if d.quote is None or not is_new_order(d):
            continue
        inv0 = usd_micros(led.inventory.get(d.market, Usd(0.0)))
        for price, sign in ((d.quote.bid, 1), (d.quote.ask, -1)):
            if price is None:
                continue
            after = inv0 + sign * usd_micros(d.quote.size)
            shrinks = abs(after) < abs(inv0)
            if g.state()[0] == TradingState.REDUCING:
                assert shrinks
            if not shrinks:
                assert abs(after) <= usd_micros(P.max_inventory_usd_per_market)
                used += usd_micros(d.quote.size)
                assert used <= max(cap, usd_micros(led.exposure()))


# --- R34, R35, R36 state ------------------------------------------------------------------------------------


def test_halt_persists_before_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed Store write leaves the gate ACTIVE (durable first)."""
    g = gate(tmp_path)

    def boom(es: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(g.store, "append_many", boom)
    with pytest.raises(OSError):
        g.halt("operator_stop", "x", now=NOW)
    assert g.state() == (TradingState.ACTIVE, None)


def test_state_change_event_fields(tmp_path: Path) -> None:
    g = gate(tmp_path)
    c = g.halt("reconcile_mismatch", "detail here", now=NOW)
    assert c is not None and (c.old, c.new, c.cause, c.who, c.at) == (
        TradingState.ACTIVE, TradingState.HALTED, "reconcile_mismatch", "gate", NOW)
    (e,) = g.store.events("state_change")
    assert e.data == {"fr": "ACTIVE", "to": "HALTED", "cz": "reconcile_mismatch", "who": "gate",
                      "detail": "detail here"}
    assert g.halt("operator_stop", "again", now=NOW) is None  # already HALTED: no second change
    assert len(list(g.store.events("state_change"))) == 1
    assert g.state() == (TradingState.HALTED, "reconcile_mismatch")


def test_restart_keeps_halt(tmp_path: Path) -> None:
    g = gate(tmp_path)
    g.trip("stale_reference", "one", now=NOW)
    g.halt("session_loss", "loss", now=NOW)
    again = gate(tmp_path)
    assert again.state() == (TradingState.HALTED, "session_loss")
    assert again.breaker_trips() == 1
    # a shutdown record on the way out does not change what comes back
    again.exit_change("shutdown", "SIGTERM", NOW)
    third = gate(tmp_path)
    assert third.state() == (TradingState.HALTED, "session_loss")
    assert check(third, [quote(BTC)])[0].code == "halted"


def test_restart_after_shutdown_active(tmp_path: Path) -> None:
    g = gate(tmp_path)
    g.exit_change("shutdown", "SIGTERM", NOW)
    assert g.state()[0] == TradingState.HALTED  # this process sends nothing more
    assert gate(tmp_path).state() == (TradingState.ACTIVE, None)


def test_breaker_escalation(tmp_path: Path) -> None:
    """3 trips across a restart -> HALTED `breaker_escalation`; a rearm starts a new count."""
    g = gate(tmp_path)
    assert g.trip("stale_reference", "1", now=NOW) is None
    assert g.trip("cancel_not_working", "2", now=NOW) is None
    g2 = gate(tmp_path)
    assert g2.breaker_trips() == 2
    change = g2.trip("stale_reference", "3", now=NOW)
    assert change is not None and (change.new, change.cause) == (TradingState.HALTED, "breaker_escalation")
    assert len(list(g2.store.events("breaker_trip"))) == 3
    g2.rearm("ack", PASS, ZERO, 0, now=NOW)
    g3 = gate(tmp_path)
    assert (g3.state()[0], g3.breaker_trips()) == (TradingState.ACTIVE, 0)
    assert g3.trip("stale_reference", "after rearm", now=NOW) is None


def test_rearm_rules(tmp_path: Path) -> None:
    g = gate(tmp_path)
    with pytest.raises(RearmRefused):
        g.rearm("ack", PASS, ZERO, 0, now=NOW)  # not HALTED
    g.halt("operator_stop", "x", now=NOW)
    fail = PreflightReport((PreflightCheck("hbar", "FAIL", "low"),), False)
    for args in ((fail, ZERO, 0), (PASS, ZERO, 1), (PASS, LossView(Usd(0.0), Usd(3.0), NOW), 0)):  # F2: the daily stop blocks; the old session never does
        with pytest.raises(RearmRefused):
            g.rearm("ack", *args, now=NOW)  # type: ignore[arg-type]
    assert g.state()[0] == TradingState.HALTED
    c = g.rearm("ack", PASS, ZERO, 0, now=NOW)
    assert (c.old, c.new, c.cause, c.who) == (TradingState.HALTED, TradingState.ACTIVE, "rearm", "operator-cli")


def test_loss_stops_halt(tmp_path: Path) -> None:
    g = gate(tmp_path)
    check(g, [], loss=LossView(Usd(0.5), Usd(3.0), NOW))
    (c,) = g.take_changes()
    assert (c.new, c.cause) == (TradingState.HALTED, "daily_loss")
    (tmp_path / "x").mkdir()
    g2 = gate(tmp_path / "x")
    check(g2, [], loss=LossView(Usd(2.0), Usd(2.0), NOW))
    assert [c.cause for c in g2.take_changes()] == ["session_loss"]


# --- R134(a) side resume counter ------------------------------------------------------------------------------


def _r134(m: MarketId) -> Decision:
    return Decision(m, DecisionKind.REFUSE, "no_usable_reference", "no F; cancelled bid 40c", "c", None, None, None,
                    None, None, None, IntentId("i-1"), "cancel")


def _wait(m: MarketId, why: str = "bid/ask resume wait: 3 quotable ticks after a cancel") -> Decision:
    return Decision(m, DecisionKind.HOLD, RESUME_WAIT, why, None, None, Prob(0.5), Prob(0.05), Prob(0.02), None, None)


def _not_quotable(m: MarketId, why: str = "no finite fair price") -> Decision:
    return Decision(m, DecisionKind.REFUSE, "no_usable_reference", why, "c", None, None, None, None, None, None)


def test_side_resume_counter(tmp_path: Path) -> None:
    g = gate(tmp_path)
    live = view(orders=[own("i-1", BTC), own("i-2", BTC, "BUY_NO", state=OrderState.PENDING_CANCEL)])
    assert g.side_resume(BTC) == {}
    check(g, [_r134(BTC)], led=live)
    assert g.side_resume(BTC) == {"BUY_YES": 0}  # only the side with a cancellable order
    check(g, [_wait(BTC)])
    assert g.side_resume(BTC) == {"BUY_YES": 1}
    check(g, [_not_quotable(BTC)])  # not quotable this tick: back to 0
    assert g.side_resume(BTC) == {"BUY_YES": 0}
    check(g, [_wait(BTC)])
    check(g, [quote(BTC, bid=None, ask=600_000)])  # the market quotes: every counted side +1
    assert g.side_resume(BTC) == {"BUY_YES": 2}
    check(g, [_wait(BTC)])
    assert g.side_resume(BTC) == {}  # 3 quotable ticks: no recent cancel any more
    check(g, [_r134(HBAR)], led=live)
    assert g.side_resume(HBAR) == {} and g.side_resume(BTC) == {}  # no own order on HBAR: nothing cancelled


def test_side_resume_reads_the_code_not_the_text(tmp_path: Path) -> None:
    """Gate ruling 3: the counter reads the shared Hold code, never the why text. A resume-wait Hold with any why
    counts; a Hold of another code whose why says "resume wait" does not."""
    g = gate(tmp_path)
    check(g, [_r134(BTC)], led=view(orders=[own("i-1", BTC), own("i-2", BTC, "BUY_NO")]))
    check(g, [_wait(BTC, "texte changé")])
    assert g.side_resume(BTC) == {"BUY_YES": 1, "BUY_NO": 1}
    fake = Decision(BTC, DecisionKind.HOLD, "resting", "bid/ask resume wait", None, None, None, None, None, None,
                    None)
    check(g, [fake])
    assert g.side_resume(BTC) == {"BUY_YES": 0, "BUY_NO": 0}


def test_resume_wait_code_is_shared_with_strategy() -> None:
    from mercatrix import strategy

    assert strategy.RESUME_WAIT is RESUME_WAIT


def test_side_resume_returns_a_copy(tmp_path: Path) -> None:
    g = gate(tmp_path)
    check(g, [_r134(BTC)], led=view(orders=[own("i-1", BTC)]))
    g.side_resume(BTC)["BUY_YES"] = 99
    assert g.side_resume(BTC) == {"BUY_YES": 0}


def test_stop_pending_store_fold(tmp_path: Path) -> None:
    from mercatrix.risk import stop_pending

    s = SqliteStore(str(tmp_path / "s.db"))
    assert stop_pending(s) is False
    s.append(StoreEvent("stop_request", NOW, {"request_id": "s1"}))
    assert stop_pending(s) is True
    s.append(StoreEvent("rearm", NOW + timedelta(seconds=1), {"epoch": 1}))
    assert stop_pending(s) is False
    s.append(StoreEvent("stop_request", NOW + timedelta(seconds=2), {"request_id": "s2"}))
    assert stop_pending(s) is True
    s.append(StoreEvent("rearm", NOW, {"epoch": 2}))  # later in the Store, earlier `at`: seq wins
    assert stop_pending(s) is False


def test_resume_wait_pulls_again_when_an_order_is_open(tmp_path: Path) -> None:
    """Gate 4a M2: fresh again but the Pull's cancel came back REJECTED (order OPEN): the resume tick Pulls again,
    so no cancel waits up to 2 ticks; the market resumes only after the order is gone."""
    g = gate(tmp_path)
    refs = {BTC: [DERIBIT]}
    check(g, [], feeds=FakeFeeds([DERIBIT]), refs=refs)
    led = view(orders=[own("i-1", BTC)])
    out = check(g, cancels(BTC)[:3], led=led, feeds=FakeFeeds(), refs=refs, now=NOW + timedelta(seconds=10))
    assert [d.kind for d in out] == [DecisionKind.PULL]
    assert BTC in g.stale_markets()


def test_one_of_two_refs_stale_is_stale(tmp_path: Path) -> None:
    """Gate 4a L4 (any-ref ruling): a market priced by two references is Pulled when only one of them is stale."""
    g = gate(tmp_path)
    out = check(g, [quote(BTC)], feeds=FakeFeeds([DERIBIT]), refs={BTC: [CHAINLINK, DERIBIT]})
    assert [(d.kind, d.code) for d in out] == [(DecisionKind.PULL, "stale_reference")]
    out = check(g, [quote(HBAR)], feeds=FakeFeeds([CHAINLINK]), refs={HBAR: [CHAINLINK, DERIBIT]})
    assert [d.kind for d in out] == [DecisionKind.PULL]
