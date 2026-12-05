"""Executor: R10 would_cross, R11 tick and minimum size, R12 price bounds, R13 pair legs, R16/R17 ledger first,
R27 startup cancel-all, R129 sizes. Everything over FakePrism (httpx MockTransport) through the real clients."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from venue_fakes import MARKET, NOW, M, clients, fake_with_market, order

from mercatrix.domain import (
    Decision,
    DecisionKind,
    IntentId,
    MarketId,
    Micros,
    OrderState,
    Prob,
    QuotePair,
    Usd,
    to_micro_shares,
)
from mercatrix.executor import Executor, cancel_all_and_wait, would_cross
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.store import SqliteStore
from mercatrix.venue import prism_wire as w
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_orders import PrismOrdersClient
from mercatrix.venue.prism_read import MarketCache

FIX = Path(__file__).parent / "fixtures" / "r111"


@dataclass
class Clock:
    t: datetime = NOW
    sleeps: list[float] = field(default_factory=list)

    def now(self) -> datetime:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += timedelta(seconds=s)


@dataclass
class Rig:
    fake: FakePrism
    read: MarketCache
    orders: PrismOrdersClient
    ledger: OrderLedger
    ex: Executor
    clock: Clock
    stop: list[bool]


def rig(tmp: Path, fake: FakePrism | None = None, **policy: object) -> Rig:
    fake = fake or fake_with_market()
    r, orders = clients(fake)
    clock = Clock()
    read = MarketCache(r, timedelta(minutes=30), clock=clock.now)
    store = SqliteStore(str(tmp / "s.db"))
    p = Policy(mode="PAPER", **policy)  # type: ignore[arg-type]
    ledger = OrderLedger(p, store)
    stop = [False]
    ex = Executor(orders, read, ledger, p, stop_requested=lambda: stop[0], clock=clock.now, sleep=clock.sleep)
    return Rig(fake, read, orders, ledger, ex, clock, stop)


def quote(bid: int | None, ask: int | None, size: float = 1.0, market: MarketId = M) -> Decision:
    return Decision(market, DecisionKind.QUOTE, "quote_ok", "F 50c", None, None, Prob(0.5), Prob(0.02), Prob(0.02),
                    QuotePair(bid=None if bid is None else Micros(bid), ask=None if ask is None else Micros(ask),
                              size=Usd(size)), None)


def places(r: Rig) -> list[tuple[int, int]]:
    """(side, limit_yes_price) of every place FakePrism received."""
    return [(f.side, f.limit_yes_price) for f in r.fake.places]


def seed_recorded_book(fake: FakePrism) -> None:
    body = base64.b64decode((FIX / "prism_getbook_btc60k.grpcweb.b64").read_text())
    fake.seed(M, list(w.decode_book(M, body, NOW).orders))


# --- R10 ------------------------------------------------------------------------------------

CROSS_CASES = {
    # our ask (YES 45c) is below a resting bid at 50c -> the ask is held, the bid (30c) rests
    "ask_below_resting_bid": ([order("f1", "BUY_YES", 500_000)], 300_000, 450_000, "BUY_NO"),
    # our bid (65c) is above a resting ask (BUY_NO at NO 40c = YES 60c) -> the bid is held, the ask (80c) rests
    "bid_above_resting_ask": ([order("f2", "BUY_NO", 400_000)], 650_000, 800_000, "BUY_YES"),
    # equal price touches: our bid 60c against the same resting ask at YES 60c -> held
    "equal_price": ([order("f3", "BUY_NO", 400_000)], 600_000, 800_000, "BUY_YES"),
}


@pytest.mark.parametrize("name", [*sorted(CROSS_CASES), "buy_no_vs_52c_seed_bid"])
def test_maker_never_crosses(tmp_path: Path, name: str, no_network: None) -> None:
    """R10: a side that would cross or touch is held `would_cross`; the other side rests; no place crosses."""
    fake = fake_with_market()
    if name == "buy_no_vs_52c_seed_bid":
        seed_recorded_book(fake)  # the recorded book: best bid 52c (Seed 0.0.10942344), best ask 94c
        bid, ask, held = 400_000, 520_000, "BUY_NO"  # our ask at 52c = BUY_NO at NO 48c, limit_yes_price 520000
    else:
        book, bid, ask, held = CROSS_CASES[name]
        fake.seed(M, book)
    r = rig(tmp_path, fake)
    d = quote(bid, ask)
    out = r.ex.apply(d)
    assert fake.crossed == []
    assert [x.status for x in out] == ["ACCEPTED"]
    rested_side = w.WIRE_SIDE_YES if held == "BUY_NO" else w.WIRE_SIDE_NO
    assert places(r) == [(rested_side, bid if held == "BUY_NO" else ask)]
    sent = r.ex.as_sent(d)
    assert sent.code == "one_sided_would_cross" and sent.kind == DecisionKind.QUOTE and sent.quote is not None
    assert (sent.quote.bid is None) == (held == "BUY_YES") and (sent.quote.ask is None) == (held == "BUY_NO")


def test_would_cross_rule() -> None:
    from mercatrix.domain import Book

    b = Book(M, (order("b", "BUY_YES", 520_000), order("a", "BUY_NO", 60_000)), NOW)  # bid 52c, ask 94c
    assert would_cross("BUY_NO", Micros(520_000), b) and would_cross("BUY_NO", Micros(500_000), b)
    assert not would_cross("BUY_NO", Micros(530_000), b)
    assert would_cross("BUY_YES", Micros(940_000), b) and not would_cross("BUY_YES", Micros(930_000), b)


_book_orders = st.lists(st.tuples(st.sampled_from(["BUY_YES", "BUY_NO"]), st.integers(1, 99)), max_size=8)


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(book=_book_orders, bid=st.one_of(st.none(), st.integers(1, 99)), ask=st.one_of(st.none(), st.integers(1, 99)))
def test_no_place_ever_crosses(tmp_path_factory: pytest.TempPathFactory, book: list[tuple[str, int]],
                               bid: int | None, ask: int | None) -> None:
    """Property (R10): for any book and any quote on the cent grid, no place crosses or touches."""
    if bid is None and ask is None or (bid is not None and ask is not None and bid >= ask):
        return
    fake = fake_with_market()
    fake.seed(M, [order(f"f{i}", s, c * 10_000) for i, (s, c) in enumerate(book)])  # type: ignore[arg-type]
    r = rig(tmp_path_factory.mktemp("x"), fake)
    r.ex.apply(quote(None if bid is None else bid * 10_000, None if ask is None else ask * 10_000))
    assert fake.crossed == []


# --- R11, R12, R129 -------------------------------------------------------------------------


@pytest.mark.parametrize(("bid", "ask", "size", "code"), [
    (405_000, 600_000, 1.0, "off_tick"),  # 40.5c is off the 1c tick
    (400_000, 600_001, 1.0, "off_tick"),
    (400_000, 600_000, 0.99, "below_min_size"),  # under USD 1
])
def test_off_tick_never_signed(tmp_path: Path, bid: int, ask: int, size: float, code: str, no_network: None) -> None:
    """R11: an off-tick price or a size under USD 1 never reaches the order client (nothing built or signed)."""
    r = rig(tmp_path)
    d = quote(bid, ask, size)
    assert r.ex.apply(d) == []
    assert r.fake.places == [] and w.CREATE_INTENT not in r.fake.requests
    assert r.ledger.view().orders == ()
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code) == (DecisionKind.HOLD, code)


@pytest.mark.parametrize("size", [0.0, -1.0, 1e-9])
def test_executor_refuses_non_positive_size(tmp_path: Path, size: float, no_network: None) -> None:
    r = rig(tmp_path)
    d = quote(400_000, 600_000, size)
    assert r.ex.apply(d) == []
    assert r.fake.requests == [] and r.ledger.view().orders == ()
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code, sent.quote) == (DecisionKind.HOLD, "non_positive_size", None)


def test_price_bounds_one_sided(tmp_path: Path, no_network: None) -> None:
    """R12: a side outside [tick, 1 - tick] is dropped, never clamped; the other side rests one-sided."""
    r = rig(tmp_path)
    d = quote(0, 400_000)  # bid at 0c is outside the band
    out = r.ex.apply(d)
    assert [x.status for x in out] == ["ACCEPTED"] and places(r) == [(w.WIRE_SIDE_NO, 400_000)]
    sent = r.ex.as_sent(d)
    assert sent.code == "one_sided_outside_tick_band" and sent.quote == QuotePair(None, Micros(400_000), Usd(1.0))


def test_outside_tick_band(tmp_path: Path, no_network: None) -> None:
    """R12: both sides outside the band -> nothing is sent; Hold `outside_tick_band`."""
    r = rig(tmp_path)
    d = quote(0, 1_000_000)
    assert r.ex.apply(d) == [] and r.fake.places == []
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code, sent.quote) == (DecisionKind.HOLD, "outside_tick_band", None)


def test_place_sizes_are_micro_shares(tmp_path: Path, no_network: None) -> None:
    """R129: USD 1 BUY_YES at 40c and BUY_NO for an ask at 40c (NO 60c), floored micro-shares."""
    r = rig(tmp_path)
    r.ex.apply(quote(300_000, 400_000))
    bid, ask = r.fake.places
    assert bid.qty_shares == to_micro_shares(Usd(1.0), "BUY_YES", Micros(300_000)) == 3_333_333
    assert ask.qty_shares == to_micro_shares(Usd(1.0), "BUY_NO", Micros(400_000)) == 1_666_666
    assert (ask.side, ask.limit_yes_price) == (w.WIRE_SIDE_NO, 400_000)
    own = {o.side: o for o in r.ledger.view().orders}
    assert own["BUY_NO"].price == 600_000 and own["BUY_NO"].state == OrderState.OPEN  # paid NO price, R129


# --- R13, R16, R17, R40 ---------------------------------------------------------------------


def test_pair_half_failure(tmp_path: Path, no_network: None) -> None:
    """R13: HTTP 500 on the ask -> the bid is cancelled; a would_cross ask -> the bid rests, one-sided."""
    r = rig(tmp_path)
    r.fake.fail_next[w.CREATE_INTENT] = [0, 500]
    d = quote(300_000, 400_000)
    out = r.ex.apply(d)
    assert [x.status for x in out] == ["ACCEPTED", "UNKNOWN"]
    bid = out[0].intent
    assert r.fake.cancels == [bid] and r.fake.state(bid) == "CANCELED"
    states = {o.intent: o.state for o in r.ledger.view().orders}
    assert states[bid] == OrderState.PENDING_CANCEL and states[out[1].intent] == OrderState.UNKNOWN_SUBMIT
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code, sent.quote) == (DecisionKind.HOLD, "leg_unknown", None)

    (tmp_path / "b").mkdir()
    r2 = rig(tmp_path / "b")
    r2.fake.seed(M, [order("f", "BUY_YES", 450_000)])  # a resting bid at 45c: our 40c ask would cross
    d2 = quote(300_000, 400_000)
    out2 = r2.ex.apply(d2)
    assert [x.status for x in out2] == ["ACCEPTED"] and r2.fake.cancels == []
    sent = r2.ex.as_sent(d2)
    assert sent.code == "one_sided_would_cross" and "ask held: would_cross" in sent.reason


def test_pair_half_failure_records_hold(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    r.fake.fail_next[w.CREATE_INTENT] = [0, 403]
    d = quote(300_000, 400_000)
    r.ex.apply(d)
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code, sent.quote) == (DecisionKind.HOLD, "leg_rejected", None)
    assert r.ex.as_sent(d) is d  # read once


def test_stop_between_legs_blocks_second_and_cancels_first(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    real = r.orders.place

    def place_then_stop(*a: object) -> object:
        res = real(*a)  # type: ignore[arg-type]
        r.stop[0] = True  # a stop request lands between the two legs
        return res

    r.orders.place = place_then_stop  # type: ignore[method-assign]
    d = quote(300_000, 400_000)
    out = r.ex.apply(d)
    assert len(out) == 1 and len(r.fake.places) == 1 and r.fake.cancels == [out[0].intent]
    assert r.ex.as_sent(d).code == "stop_requested"


def test_reused_intent_is_refused_not_retried(tmp_path: Path, no_network: None) -> None:
    """R16: an intent id the Store already holds is refused before any send, and never retried."""
    r = rig(tmp_path)
    fixed = IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")
    r.orders.new_intent_id = lambda now: fixed  # type: ignore[method-assign]
    r.ex.apply(quote(300_000, None))
    assert len(r.fake.places) == 1
    d = quote(310_000, None)
    assert r.ex.apply(d) == []
    assert len(r.fake.places) == 1  # nothing sent the second time
    assert r.ex.as_sent(d).code == "ledger_refused"


def test_ledger_record_before_send(tmp_path: Path, no_network: None) -> None:
    """R17: the order_create_pending event is in the Store when the place goes out."""
    r = rig(tmp_path)
    real = r.orders.place
    seen: list[int] = []

    def check(intent: IntentId, *a: object) -> object:
        seen.append(len([e for e in r.ledger.store.events("order_create_pending") if e.data["intent"] == intent]))
        return real(intent, *a)  # type: ignore[arg-type]

    r.orders.place = check  # type: ignore[method-assign]
    r.ex.apply(quote(300_000, 400_000))
    assert seen == [1, 1]


def test_pull_and_reprice_cancel_by_id(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    out = r.ex.apply(quote(300_000, 400_000))
    ids = sorted(x.intent for x in out if x.intent)
    pull = Decision(M, DecisionKind.PULL, "stale_reference", "pull", None, None, None, None, None, None, None)
    r.ex.apply(pull)
    assert sorted(r.fake.cancels) == ids
    assert {o.state for o in r.ledger.view().orders} == {OrderState.PENDING_CANCEL}


def test_take_is_never_sent(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    d = Decision(M, DecisionKind.TAKE, "take", "stale", None, None, None, None, None, None, None)
    assert r.ex.apply(d) == [] and r.fake.requests == []
    assert r.ex.as_sent(d).code == "take_not_live"


def test_resend_cancels_records_first(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path, cancel_resend_after_s=1.0)
    r.fake.never_remove.add("x")
    (res,) = r.ex.apply(quote(300_000, None))
    r.ex.cancel_intents([res.intent])  # type: ignore[list-item]
    r.clock.t += timedelta(seconds=2)
    due = r.ledger.due_resends(r.clock.t)
    r.ex.resend_cancels(due)
    assert r.fake.cancels == [res.intent, res.intent]
    assert len(list(r.ledger.store.events("order_cancel_resend"))) == 1


# --- R27 ------------------------------------------------------------------------------------


def previous_run_orders(fake: FakePrism, n: int) -> list[IntentId]:
    """Orders a previous run left on the venue (placed through another client; this ledger never saw them)."""
    _, other = clients(fake)
    ids = []
    for k in range(n):
        i = other.new_intent_id(NOW - timedelta(hours=1, seconds=k))
        other.place(i, M, "BUY_YES", Micros(100_000 + 10_000 * k), to_micro_shares(Usd(1.0), "BUY_YES",
                                                                                  Micros(100_000)))
        ids.append(i)
    return ids


def test_startup_cancel_all_and_wait(tmp_path: Path, no_network: None) -> None:
    """R27: intents come from GetUserPortfolio (the new ledger is empty); each is cancelled by id; the wait ends
    after 2 reads no longer show them."""
    fake = fake_with_market(cancel_delay_reads=1)
    ids = previous_run_orders(fake, 2)
    r = rig(tmp_path, fake)
    assert r.ledger.view().orders == ()
    left = cancel_all_and_wait(r.read, r.ex, "0x" + "1" * 40, missed_reads=2, timeout_s=60)
    assert left == 0
    assert sorted(fake.cancels) == sorted(ids) and all(fake.state(i) == "CANCELED" for i in ids)
    assert (r.clock.t - NOW).total_seconds() < 60


def test_resting_after_cancel_all_halts(tmp_path: Path, no_network: None) -> None:
    """R27: FakePrism never removes one order -> the count left is 1 when the timeout ends (the agent then halts
    `resting_after_cancel_all`, test_startup_halts_on_resting)."""
    fake = fake_with_market()
    ids = previous_run_orders(fake, 2)
    fake.never_remove.add(ids[0])
    r = rig(tmp_path, fake)
    left = cancel_all_and_wait(r.read, r.ex, "0x" + "1" * 40, missed_reads=2, timeout_s=60)
    assert left == 1
    assert 60 <= (r.clock.t - NOW).total_seconds() < 63
    assert fake.state(ids[1]) == "CANCELED" and fake.state(ids[0]) == "OPEN"


def test_cancel_all_with_nothing_open_returns_at_once(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    assert cancel_all_and_wait(r.read, r.ex, "0x" + "1" * 40, missed_reads=2, timeout_s=60) == 0
    assert len(r.clock.sleeps) == 1 and r.fake.cancels == []


def test_market_tick_from_cache(tmp_path: Path, no_network: None) -> None:
    """R26: the executor's tick check reads the cached markets: one GetMarkets for many sends."""
    r = rig(tmp_path)
    for k in range(3):
        r.ex.apply(quote(100_000 + 10_000 * k, None))
    assert r.fake.requests.count(w.GET_MARKETS) == 1
    assert MARKET.tick == 10_000
