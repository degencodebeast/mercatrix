"""Ticket 2 money rules as Hypothesis properties (registered profiles, tests/conftest.py): fill math and dedupe
(R19), entry price (R21), filled never decreases (R15), cancel resends (R106)."""

from __future__ import annotations

import itertools
from datetime import timedelta

from hypothesis import given
from hypothesis import strategies as st
from ledger_helpers import T0, M, at

from mercatrix.domain import (
    Book,
    BookOrder,
    FillEvent,
    IntentId,
    Micros,
    OrderState,
    Portfolio,
    PrismKey,
    Prob,
    Side,
    SubmitResult,
    Usd,
)
from mercatrix.ledger import EPS, SHARE_TOL, OrderLedger, fill_id, next_entry, signed_size, yes_price
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore

SIDES: tuple[Side, ...] = ("BUY_YES", "BUY_NO")
cents = st.integers(min_value=1, max_value=99).map(lambda c: Micros(c * 10_000))
usd = st.integers(min_value=1, max_value=500).map(lambda c: c / 100)  # USD 0.01 .. 5.00


def _ledger() -> OrderLedger:
    return OrderLedger(Policy(mode="PAPER"), SqliteStore(":memory:"))


fills = st.lists(
    st.tuples(st.integers(min_value=0, max_value=7), st.sampled_from(SIDES), usd, cents),
    min_size=1, max_size=20,
)


@given(fills, st.data())
def test_fill_fold_dedupes_and_sums(raw: list[tuple[int, Side, float, Micros]], data: st.DataObject) -> None:
    """Any delivery order, with any fill delivered again by a second source: each fill id counts once, and the
    position is the signed sum of the distinct fills. A restart folds the same numbers from the Store."""
    events = [FillEvent(f"id-{k}", IntentId(f"x-{n}"), M, side, Usd(size), price, Usd(0.0))
              for k, (n, side, size, price) in enumerate(raw)]
    distinct = {f.fill_id: f for f in events}
    delivered = data.draw(st.permutations(events + data.draw(st.lists(st.sampled_from(events), max_size=10))))
    store = SqliteStore(":memory:")
    led = OrderLedger(Policy(mode="PAPER"), store)
    counted = [led.on_fill(f, T0) for f in delivered]
    assert sum(counted) == len(distinct)
    want = sum(signed_size(f.side, f.shares_usd) for f in distinct.values())
    got = led.view().inventory.get(M, 0.0)
    assert abs(got - want) < 1e-6
    assert len(list(store.events("fill"))) == len(distinct)
    again = OrderLedger(Policy(mode="PAPER"), store)
    assert abs(again.view().inventory.get(M, 0.0) - got) < 1e-9
    assert again.entry_price(M) == led.entry_price(M)


@given(st.floats(-5, 5), st.floats(0.01, 0.99), st.floats(-5, 5).filter(lambda d: abs(d) > 1e-6), st.floats(0.01, 0.99))
def test_entry_price_properties(q: float, e: float, dq: float, x: float) -> None:
    q_new, e_new = next_entry(q, e if abs(q) > EPS else None, dq, x)
    assert abs(q_new - (q + dq)) < 1e-9 or abs(q + dq) <= EPS
    if abs(q + dq) <= EPS:
        assert (q_new, e_new) == (0.0, None)
    elif abs(q) <= EPS:
        assert e_new == x
    elif q * dq > 0:  # add: the average lies between the old entry and the fill price
        assert e_new is not None and min(e, x) - 1e-12 <= e_new <= max(e, x) + 1e-12
    elif abs(dq) < abs(q):  # reduce
        assert e_new == e
    else:  # flip
        assert e_new == x


@given(st.lists(st.integers(min_value=0, max_value=100), min_size=1, max_size=15), st.sampled_from(SIDES), cents)
def test_book_filled_never_decreases(seen_pct: list[int], side: Side, price: Micros) -> None:
    """Book reads report any cumulative filled values, also lower ones (stale reads). The order's filled size
    is the running max, each strict rise is one fill, and the position equals the filled size."""
    led = _ledger()
    i = IntentId("i-1")
    led.before_send(i, M, side, price, Usd(1.0), Prob(0.5), T0)
    led.on_submit(i, SubmitResult(i, None, "ACCEPTED"), T0)
    high, rises = 0.0, 0
    for n, pct in enumerate(seen_pct, start=1):
        if led.order(i).state == OrderState.FILLED:
            break
        v = pct / 100
        rises += v > high + EPS
        high = max(high, v)
        bo = BookOrder(i, "0.0.1", side, price, Usd(1.0), Usd(v), Usd(1.0 - v), None)
        led.reconcile({M: Book(M, (bo,), at(n))}, Portfolio((), {}, True), at(n))
        o = led.order(i)
        assert abs(o.filled - high) < 1e-9
        assert len(led.fills()) == rises
        assert abs(led.view().inventory.get(M, 0.0) - signed_size(side, high)) < 1e-9
        assert (o.state == OrderState.FILLED) == (high >= 1.0 - EPS)
    assert yes_price(side, price) == (price if side == "BUY_YES" else 1_000_000 - price) / 1_000_000


@given(st.lists(st.integers(min_value=1, max_value=45), min_size=1, max_size=60))
def test_resends_spaced_and_capped(gaps: list[int]) -> None:
    """Ticks at any spacing: resends are at least cancel_resend_after_s apart, at most cancel_resend_max, and
    a resend happens on the first tick at or after each due time."""
    p = Policy(mode="PAPER")
    led = OrderLedger(p, SqliteStore(":memory:"))
    i = IntentId("i-1")
    led.before_send(i, M, "BUY_YES", Micros(400_000), Usd(1.0), Prob(0.5), T0)
    led.before_cancel(i, T0)
    sent = [T0]
    now = T0
    for g in gaps:
        now += timedelta(seconds=g)
        for x in led.due_resends(now):
            assert led.on_resend(x, now) is False
            sent.append(now)
        due_at = sent[-1] + timedelta(seconds=p.cancel_resend_after_s)
        assert len(sent) - 1 == p.cancel_resend_max or now < due_at
    assert len(sent) - 1 <= p.cancel_resend_max
    assert all((b - a).total_seconds() >= p.cancel_resend_after_s for a, b in itertools.pairwise(sent))
    assert led.order(i).cancel_sends == len(sent) - 1
    assert led.order(i).cancel_sent_at == sent[-1]


def test_fill_id_stable() -> None:
    a = fill_id(IntentId("i-1"), 0.4)
    assert a == fill_id(IntentId("i-1"), 0.1 + 0.3)  # float noise below one micro-USD: same id
    assert a != fill_id(IntentId("i-1"), 0.5) and a != fill_id(IntentId("i-2"), 0.4)


@given(st.sampled_from(SIDES), cents, st.integers(1, 400), st.integers(0, 100), st.integers(0, 500),
       st.integers(0, 300))
def test_inference_fills_only_the_growth(side: Side, price: Micros, size_c: int, filled_pct: int, growth_c: int,
                                         start_c: int) -> None:
    """R128: one order gone with no cancel sent. Inferred fill = min(growth, rest) at the limit price; the
    position after it never passes the venue's; a HALT exactly when the growth is short of the rest."""
    size = size_c / 100
    filled = round(size * filled_pct / 100, 6)
    if filled >= size - EPS:
        return
    growth, start = growth_c / 100, start_c / 100
    key = PrismKey(M, "YES" if side == "BUY_YES" else "NO")
    led = _ledger()
    i = IntentId("i-1")
    led.before_send(i, M, side, price, Usd(size), Prob(0.5), T0)
    seen = BookOrder(i, "0.0.1", side, price, Usd(size), Usd(filled), Usd(size - filled), None)
    venue = start + filled
    led.reconcile({M: Book(M, (seen,), at(1))}, Portfolio((), {key: Usd(venue)}, True), at(1))
    for s in (11, 21):
        problems = led.reconcile({M: Book(M, (), at(s))}, Portfolio((), {key: Usd(venue + growth)}, True), at(s))
    rest = size - filled
    o = led.order(i)
    inferred = o.filled - filled
    assert abs(inferred - (rest if growth >= rest - SHARE_TOL else min(growth, rest))) < 1e-6
    assert all(f.price == price for f in led.fills())
    assert (o.state == OrderState.FILLED) == (growth >= rest - SHARE_TOL)
    assert ([c for c, _ in problems] == ["reconcile_mismatch"]) == (growth < rest - SHARE_TOL)
