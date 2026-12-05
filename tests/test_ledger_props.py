"""Ticket 2 money rules as Hypothesis properties (registered profiles, tests/conftest.py): fill math and dedupe
(R19), entry price (R21), filled never decreases (R15), cancel resends (R106), fill inference (R128). Sizes are
integer micro-shares (R129)."""

from __future__ import annotations

from datetime import timedelta
from itertools import pairwise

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
    Shares,
    Side,
    SubmitResult,
    Usd,
    usd_micros,
)
from mercatrix.ledger import SHARE_TOL, OrderLedger, fill_id, net_usd, next_entry, signed_size, yes_price
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore

SIDES: tuple[Side, ...] = ("BUY_YES", "BUY_NO")
cents = st.integers(min_value=1, max_value=99).map(lambda c: Micros(c * 10_000))
shares = st.integers(min_value=1, max_value=5_000_000).map(Shares)  # up to 5 shares


def _ledger() -> OrderLedger:
    return OrderLedger(Policy(mode="PAPER"), SqliteStore(":memory:"))


fills = st.lists(st.tuples(st.integers(min_value=0, max_value=7), st.sampled_from(SIDES), shares, cents),
                 min_size=1, max_size=20)


@given(fills, st.data())
def test_fill_fold_dedupes_and_sums(raw: list[tuple[int, Side, Shares, Micros]], data: st.DataObject) -> None:
    """Any delivery order, with any fill delivered again by a second source: each fill id counts once, and the
    net position is the signed sum of the distinct fills, exactly. A restart folds the same numbers."""
    events = [FillEvent(f"id-{k}", IntentId(f"x-{n}"), M, side, size, price, Usd(0.0))
              for k, (n, side, size, price) in enumerate(raw)]
    distinct = {f.fill_id: f for f in events}
    delivered = data.draw(st.permutations(events + data.draw(st.lists(st.sampled_from(events), max_size=10))))
    store = SqliteStore(":memory:")
    led = OrderLedger(Policy(mode="PAPER"), store)
    counted = [led.on_fill(f, T0) for f in delivered]
    assert sum(counted) == len(distinct)
    assert led.position(M) == sum(signed_size(f.side, f.shares) for f in distinct.values())
    assert len(list(store.events("fill"))) == len(distinct)
    again = OrderLedger(Policy(mode="PAPER"), store)
    assert again.position(M) == led.position(M)
    assert again.view().inventory == led.view().inventory
    assert usd_micros(led.view().inventory.get(M, Usd(0.0))) == usd_micros(net_usd(led.position(M),
                                                                                    led.entry_price(M)))


@given(st.integers(-5_000_000, 5_000_000), st.floats(0.01, 0.99), st.integers(-5_000_000, 5_000_000).filter(bool),
       st.floats(0.01, 0.99))
def test_entry_price_properties(q: int, e: float, dq: int, x: float) -> None:
    q_new, e_new = next_entry(q, e if q else None, dq, x)
    assert q_new == q + dq
    if q + dq == 0:
        assert e_new is None
    elif q == 0:
        assert e_new == x
    elif q * dq > 0:  # add: the average lies between the old entry and the fill price
        assert e_new is not None and min(e, x) - 1e-12 <= e_new <= max(e, x) + 1e-12
    elif abs(dq) < abs(q):  # reduce
        assert e_new == e
    else:  # flip
        assert e_new == x


@given(st.lists(st.integers(min_value=0, max_value=1_000_000), min_size=1, max_size=15), st.sampled_from(SIDES),
       cents)
def test_book_filled_never_decreases(seen: list[int], side: Side, price: Micros) -> None:
    """Book reads report any cumulative filled values, also lower ones (stale reads). The order's filled size
    is the running max, each strict rise is one fill, and the position equals the filled size."""
    led = _ledger()
    i = IntentId("i-1")
    size = Shares(1_000_000)
    led.before_send(i, M, side, price, size, Prob(0.5), T0)
    led.on_submit(i, SubmitResult(i, None, "ACCEPTED"), T0)
    high, rises = 0, 0
    for n, v in enumerate(seen, start=1):
        if led.order(i).state == OrderState.FILLED:
            break
        rises += v > high
        high = max(high, v)
        bo = BookOrder(i, "0.0.1", side, price, size, Shares(v), Shares(size - v), None)
        led.reconcile({M: Book(M, (bo,), at(n))}, Portfolio((), {}, True), at(n))
        o = led.order(i)
        assert o.filled == high
        assert len(led.fills()) == rises
        assert led.position(M) == signed_size(side, high)
        assert (o.state == OrderState.FILLED) == (high == size)
    assert yes_price(side, price) == (price if side == "BUY_YES" else 1_000_000 - price) / 1_000_000


@given(st.lists(st.integers(min_value=1, max_value=45), min_size=1, max_size=60))
def test_resends_spaced_and_capped(gaps: list[int]) -> None:
    """Ticks at any spacing: resends are at least cancel_resend_after_s apart, at most cancel_resend_max, and
    a resend happens on the first tick at or after each due time."""
    p = Policy(mode="PAPER")
    led = OrderLedger(p, SqliteStore(":memory:"))
    i = IntentId("i-1")
    led.before_send(i, M, "BUY_YES", Micros(400_000), Shares(2_500_000), Prob(0.5), T0)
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
    assert all((b - a).total_seconds() >= p.cancel_resend_after_s for a, b in pairwise(sent))
    assert led.order(i).cancel_sends == len(sent) - 1
    assert led.order(i).cancel_sent_at == sent[-1]


def test_fill_id_stable() -> None:
    a = fill_id(IntentId("i-1"), Shares(400_000))
    assert a == fill_id(IntentId("i-1"), Shares(400_000))
    assert a != fill_id(IntentId("i-1"), Shares(400_001)) and a != fill_id(IntentId("i-2"), Shares(400_000))


@given(st.sampled_from(SIDES), cents, st.integers(1, 4_000_000), st.integers(0, 100), st.integers(0, 5_000_000),
       st.integers(0, 3_000_000))
def test_inference_fills_only_the_growth(side: Side, price: Micros, size: int, filled_pct: int, growth: int,
                                         start: int) -> None:
    """R128 on micro-shares: one order gone with no cancel sent. Inferred fill = the rest when the growth reaches it
    (within one micro-share), else the growth (if any), at the limit price; a HALT exactly when the growth is not
    the rest (short, or over it)."""
    filled = size * filled_pct // 100
    if filled >= size:
        return
    key = PrismKey(M, "YES" if side == "BUY_YES" else "NO")
    led = _ledger()
    i = IntentId("i-1")
    led.before_send(i, M, side, price, Shares(size), Prob(0.5), T0)
    seen = BookOrder(i, "0.0.1", side, price, Shares(size), Shares(filled), Shares(size - filled), None)
    venue = start + filled
    led.reconcile({M: Book(M, (seen,), at(1))}, Portfolio((), {key: Shares(venue)}, True), at(1))
    for s in (11, 21):
        problems = led.reconcile({M: Book(M, (), at(s))}, Portfolio((), {key: Shares(venue + growth)}, True),
                                 at(s))
    rest = size - filled
    full = growth >= rest - SHARE_TOL
    exact = full and growth <= rest + SHARE_TOL  # over the remainder is a HALT (F3), still never over the size
    o = led.order(i)
    assert o.filled - filled == (rest if full else (growth if growth > SHARE_TOL else 0))
    assert all(f.price == price for f in led.fills())
    assert (o.state == OrderState.FILLED) == full
    assert ([c for c, _ in problems] == ["reconcile_mismatch"]) == (not exact)
