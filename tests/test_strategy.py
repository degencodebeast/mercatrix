"""decide() (ticket 9): pure; Refuse / Quote / Reprice / Hold, never Pull or Take (R62-R67, R119, R10, R12,
R23, R60). Seam 2 of spec 6: no fakes needed beyond plain values."""

from __future__ import annotations

import ast
import dataclasses
import json
import math
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from hypothesis import given
from hypothesis import strategies as st
from identity_fakes import FakeRuleReader, recorded

from mercatrix import strategy as strategy_mod
from mercatrix.domain import (
    MICROS_PER_UNIT,
    BookOrder,
    Decision,
    DecisionKind,
    FairPrice,
    IdentityResult,
    IntentId,
    MarketId,
    MarketView,
    MatchClass,
    Micros,
    OrderState,
    OwnOrder,
    PrismMarket,
    Prob,
    RefKey,
    RepriceState,
    Shares,
    Side,
    TextHash,
    Usd,
)
from mercatrix.feeds.keys import dated_key, record_ref
from mercatrix.identity import rules as rules_mod
from mercatrix.policy import Policy, load_policy
from mercatrix.pricer import PriceBook, record_extras
from mercatrix.records import decode, encode, encoded_len
from mercatrix.strategy import (
    MercatrixStrategy,
    decide_take,
    half_spread,
    needs_reprice,
    quote_prices,
    yes_price,
)

P, _ = load_policy(str(PAPER_POLICY))
NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
M = MarketId("m-btc")
TICK = Micros(10_000)
TARGET = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
DERIBIT = dated_key(RefKey("deribit", "BTC-18DEC26-60000-C", "60000"), TARGET)
DIP = RefKey("polymarket", "will-bitcoin-dip-to-60k-in-december-2026", None)
HBAR = dated_key(RefKey("price_model:HBAR", "HBAR-USD", "0.25"), TARGET)
DIP_CLAUSE = "observation single_reading vs any_time_in_period (other event)"
SEED = "0.0.10942344"
OTHER = "0.0.555"
STRAT = MercatrixStrategy()

PRISM = PrismMarket(M, "BTC >= 60k on Dec 16", "rules", TARGET, TICK)


def usable(key: RefKey = DERIBIT, match: MatchClass = MatchClass.ADJUSTABLE) -> IdentityResult:
    return IdentityResult(M, key, match, ("basis",), None, None, TextHash("a" * 64), TextHash("b" * 64))


def rejected() -> IdentityResult:
    return IdentityResult(M, DIP, MatchClass.DIFFERENT, (DIP_CLAUSE,), None, None, None, None)


def fair(f: float, u: float = 0.005, sigma: float = 0.0, at: datetime = NOW, src: RefKey = DERIBIT) -> FairPrice:
    return FairPrice(M, Prob(f), Prob(u), sigma, (src,), at)


def border(intent: str, side: Side, yes_cents: float, owner: str = OTHER, remaining: float = 5.0) -> BookOrder:
    """A foreign order at a YES price (a BUY_NO carries the NO price, 1 - YES); `remaining` in whole shares."""
    yes = round(yes_cents * 10_000)
    price = Micros(yes if side == "BUY_YES" else MICROS_PER_UNIT - yes)
    sh = Shares(round(remaining * MICROS_PER_UNIT))
    return BookOrder(IntentId(intent), owner, side, price, sh, Shares(0), sh, None)


def own(intent: str, side: Side, yes_cents: float, fair_at_quote: float, state: OrderState = OrderState.OPEN
        ) -> OwnOrder:
    yes = round(yes_cents * 10_000)
    price = Micros(yes if side == "BUY_YES" else MICROS_PER_UNIT - yes)
    return OwnOrder(IntentId(intent), None, M, side, price, Shares(2_000_000), Shares(0), state, 0, NOW - timedelta(minutes=5),
                    NOW - timedelta(minutes=5), None, None, Prob(fair_at_quote), None, 0)


def view(
    f: FairPrice | None,
    identity: Sequence[IdentityResult] = (usable(),),
    foreign: Sequence[tuple[BookOrder, datetime]] = (),
    own_orders: Sequence[OwnOrder] = (),
    repricing: RepriceState = "none",
    reprice_id: str | None = None,
    history: PriceBook | None = None,
    inventory: float = 0.0,
    market: PrismMarket = PRISM,
    side_resume: dict[Side, int] | None = None,
) -> MarketView:
    return MarketView(market, tuple(identity), f, repricing, IntentId(reprice_id) if reprice_id else None,
                      tuple(own_orders), Usd(inventory), tuple(foreign), frozenset(P.seed_accounts), history, NOW,
                      side_resume=side_resume or {})


def kinds(ds: Sequence[Decision]) -> list[tuple[DecisionKind, str]]:
    return [(d.kind, d.code) for d in ds]


def history(*points: tuple[timedelta, float]) -> PriceBook:
    b = PriceBook()
    for ago, f in points:
        b.update(fair(f, at=NOW - ago))
    return b


def record(d: Decision) -> dict[str, object]:
    return decode(encode(d, "f" * 64, "uaid:paper:t", {"t": NOW, "ri": "01a21f39"})).fields


# --- R62: pure -------------------------------------------------------------------------------


def test_decide_is_pure() -> None:
    """Same MarketView twice -> same Decisions; the view is not changed; the module has no clock, randomness,
    network or file access (ADR 0001)."""
    hist = history((timedelta(minutes=40), 0.70), (timedelta(0), 0.20))
    v = view(fair(0.20), (usable(), rejected()),
             foreign=[(border("i-seed", "BUY_YES", 52, owner=SEED), NOW - timedelta(minutes=30))],
             own_orders=[own("i-own", "BUY_YES", 15, 0.22)], history=hist)
    snapshot = repr(v)
    first = STRAT.decide(v, P)
    assert first == STRAT.decide(v, P) == MercatrixStrategy().decide(v, P)
    assert repr(v) == snapshot
    src = Path(strategy_mod.__file__).read_text()
    tree = ast.parse(src)
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & {"time", "random", "secrets", "socket", "httpx", "urllib", "os", "uuid", "requests"}
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {"now", "utcnow", "today", "time", "monotonic"}
    names = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "open" not in names
    assert not any("prism_orders" in m for m in imported | {(n.module or "") for n in ast.walk(tree)
                                                           if isinstance(n, ast.ImportFrom)})


# --- R60: Rejected reference is not a Refuse ---------------------------------------------------


def test_rejected_reference_still_quoted() -> None:
    """Scene 3 at the decide() seam: Deribit ADJUSTABLE + dip-to-60k DIFFERENT -> Quote with the clause."""
    out = STRAT.decide(view(fair(0.40), (usable(), rejected())), P)
    assert kinds(out) == [(DecisionKind.QUOTE, "quote")]
    d = out[0]
    assert d.clause == DIP_CLAUSE and d.match == MatchClass.ADJUSTABLE
    assert d.quote is not None and d.quote.bid == 380_000 and d.quote.ask == 420_000
    # the Quote record carries Deribit under `ref` and the dip-to-60k reference under `rj` (R130)
    r = decode(encode(d, "f" * 64, "uaid:paper:t",
                      {"t": NOW, "ri": "01a21f39", **record_extras((usable(), rejected()), fair(0.40))})).fields
    assert (r["k"], r["ref"], r["rj"], r["rn"], r["cl"]) == ("quote", [record_ref(DERIBIT)], [record_ref(DIP)], 2,
                                                             DIP_CLAUSE)


def test_refuse_when_no_usable_reference() -> None:
    out = STRAT.decide(view(fair(0.40), (rejected(),)), P)
    assert kinds(out) == [(DecisionKind.REFUSE, "rejected_reference")]
    assert out[0].clause == DIP_CLAUSE and out[0].quote is None and out[0].fair is None
    gate = IdentityResult(M, None, MatchClass.DIFFERENT, ("no_llm_key",), None, None, None, None)
    out = STRAT.decide(view(None, (gate,)), P)
    assert kinds(out) == [(DecisionKind.REFUSE, "no_llm_key")] and out[0].clause == "no_llm_key"
    assert kinds(STRAT.decide(view(None, ()), P)) == [(DecisionKind.REFUSE, "no_reference")]


def test_no_finite_f_refuses() -> None:
    """Controller ruling: no finite F -> Refuse `no_usable_reference` (never a quote from NaN)."""
    assert kinds(STRAT.decide(view(None), P)) == [(DecisionKind.REFUSE, "no_usable_reference")]
    for bad in (math.nan, math.inf):
        for f in (fair(bad), fair(0.4, u=bad), fair(0.4, sigma=bad)):
            out = STRAT.decide(view(f), P)
            assert kinds(out) == [(DecisionKind.REFUSE, "no_usable_reference")]
            assert out[0].fair is None and out[0].u is None and out[0].quote is None
            assert json.dumps(record(out[0]), allow_nan=False)


# --- R63: new markets get an identity check and a Quote ----------------------------------------


def test_new_market_quoted_at_decide() -> None:
    """A market with no orders and no history, whose Identity check passes, is quoted."""
    out = STRAT.decide(view(fair(0.55), history=PriceBook()), P)
    assert kinds(out) == [(DecisionKind.QUOTE, "quote")]


# --- R67: half-spread ---------------------------------------------------------------------------


def test_half_spread_formula() -> None:
    p = dataclasses.replace(P, a_u=1.5, b_sigma=2.0, t_cancel_s=64.0, delta_min=Prob(0.02))
    f = fair(0.5, u=0.03, sigma=0.004)
    assert half_spread(f, p, Prob(0.007)) == pytest.approx(1.5 * 0.03 + 2.0 * 0.004 * 8.0 + 0.007)
    assert half_spread(fair(0.5, u=0.001, sigma=0.0), p, Prob(0.0)) == 0.02  # floor delta_min
    q = quote_prices(f, half_spread(f, p, Prob(0.0)), Usd(0.0), p, TICK)
    assert q is not None and q.bid is not None and q.ask is not None
    assert q.bid < q.ask and q.bid <= (0.5 - 0.109) * MICROS_PER_UNIT and q.ask >= (0.5 + 0.109) * MICROS_PER_UNIT
    assert (q.bid, q.ask, q.size) == (390_000, 610_000, p.unit_usd)


def test_inventory_skew_psi() -> None:
    p = dataclasses.replace(P, psi=0.05)
    q = quote_prices(fair(0.5), Prob(0.02), Usd(1.0), p, TICK)  # long 1 USD: center 45c
    assert q is not None and (q.bid, q.ask) == (430_000, 470_000)


# --- R12, story 43: tick band -------------------------------------------------------------------


def test_outside_tick_band() -> None:
    low = STRAT.decide(view(fair(0.03)), P)
    assert kinds(low) == [(DecisionKind.QUOTE, "quote")]
    assert low[0].quote is not None and low[0].quote.bid is None and low[0].quote.ask == 50_000
    assert "bid outside tick band" in low[0].reason
    high = STRAT.decide(view(fair(0.97)), P)
    assert high[0].quote is not None and high[0].quote.ask is None and high[0].quote.bid == 950_000
    wide = STRAT.decide(view(fair(0.5, u=0.5)), P)  # bid 0c and ask 100c: both outside [tick, 1 - tick]
    assert kinds(wide) == [(DecisionKind.HOLD, "outside_tick_band")]
    assert wide[0].quote is None


def test_price_bounds_never_clamped() -> None:
    q = quote_prices(fair(0.06), Prob(0.055), Usd(0.0), P, TICK)  # bid 0.5c -> floor 0 -> dropped, not 1c
    assert q is not None and q.bid is None and q.ask == 120_000


def test_bad_tick_holds() -> None:
    bad = dataclasses.replace(PRISM, tick=Micros(0))
    assert kinds(STRAT.decide(view(fair(0.5), market=bad), P)) == [(DecisionKind.HOLD, "bad_tick")]
    odd = dataclasses.replace(PRISM, tick=Micros(30_000))
    assert kinds(STRAT.decide(view(fair(0.5), market=odd), P)) == [(DecisionKind.HOLD, "bad_tick")]


# --- R10 in decide: would_cross ---------------------------------------------------------------


def test_would_cross_holds_one_side() -> None:
    """Our ask would cross a resting 52c bid: its own Hold; the bid side still quotes."""
    v = view(fair(0.50), foreign=[(border("i-b", "BUY_YES", 52, remaining=0.5), NOW)])
    out = STRAT.decide(v, P)
    assert kinds(out) == [(DecisionKind.HOLD, "would_cross"), (DecisionKind.QUOTE, "quote")]
    assert "ask 52c would cross resting bid 52c" == out[0].reason
    assert out[1].quote is not None and out[1].quote.ask is None and out[1].quote.bid == 480_000
    # touching a resting ask (BUY_NO at 52c NO = YES ask 48c) also counts
    v2 = view(fair(0.50), foreign=[(border("i-a", "BUY_NO", 48), NOW)])
    out2 = STRAT.decide(v2, P)
    assert kinds(out2) == [(DecisionKind.HOLD, "would_cross"), (DecisionKind.QUOTE, "quote")]
    assert out2[1].quote is not None and out2[1].quote.bid is None and out2[1].quote.ask == 520_000


def test_both_sides_cross_only_cross_holds() -> None:
    v = view(fair(0.50), foreign=[(border("i-b", "BUY_YES", 53), NOW), (border("i-a", "BUY_NO", 47), NOW)])
    assert kinds(STRAT.decide(v, P)) == [(DecisionKind.HOLD, "would_cross")] * 2


# --- R64: venue_seed ----------------------------------------------------------------------------


def test_venue_seed_never_taken() -> None:
    """Scene 4: a Seed bid 52c with F 20c passes edge - u > 20c -> Hold venue_seed with tk, tkn, sp, sxg; plus
    the would_cross ask Hold; never a Take."""
    first_seen = NOW - timedelta(minutes=30)
    hist = history((timedelta(minutes=45), 0.60), (timedelta(minutes=30), 0.58), (timedelta(0), 0.20))
    seed = border("i-seed", "BUY_YES", 52, owner=SEED, remaining=4.0)
    v = view(fair(0.20, u=0.01), foreign=[(seed, first_seen)], history=hist)
    out = STRAT.decide(v, P)
    assert kinds(out) == [(DecisionKind.HOLD, "venue_seed"), (DecisionKind.HOLD, "would_cross"),
                          (DecisionKind.QUOTE, "quote")]
    assert all(d.kind != DecisionKind.TAKE for d in out)
    d = out[0]
    assert d.take is not None and d.quote is None
    sp = d.take.staleness
    assert (d.take.target, d.take.side, d.take.price, d.take.size) == ("i-seed", "BUY_NO", 480_000, 1.0)
    assert (sp.age_source, sp.age, sp.fair_at_first_seen, sp.fair_now) == ("first_seen", timedelta(minutes=30),
                                                                          0.58, 0.20)
    assert sp.result == "proven" and sp.size_x_gap_usd == pytest.approx(4.0 * 0.32)
    r = record(d)
    assert r["k"] == "hold" and r["code"] == "venue_seed"
    assert r["tk"] == {"id": "i-seed", "age": 1800, "ff": 58.0, "p": 48.0}
    assert (r["tkn"], r["sp"], r["sxg"]) == ("first_seen", "proven", 1.28)
    assert "never taken" in str(r["why"])


def test_seed_order_older_than_history() -> None:
    """E5: 7-day-old Seed bid, empty history -> Hold venue_seed, sp unknown_seen_before_start, no fabricated F."""
    seed = border("i-old", "BUY_YES", 52, owner=SEED, remaining=2.0)
    for hist in (PriceBook(), None, history((timedelta(0), 0.20))):
        v = view(fair(0.20), foreign=[(seed, NOW - timedelta(days=7))], history=hist)
        d = decide_take(v, P)
        assert d is not None and d.code == "venue_seed" and d.take is not None
        sp = d.take.staleness
        assert sp.result == "unknown_seen_before_start" and sp.fair_at_first_seen is None
        assert sp.age == timedelta(days=7) and sp.size_x_gap_usd == pytest.approx(2.0 * 0.32)
        r = record(d)
        assert r["sp"] == "unknown_seen_before_start" and r["tk"]["ff"] is None  # type: ignore[index]
        assert r["tk"]["age"] == 7 * 86400  # type: ignore[index]


def test_seed_age_from_uuid7(monkeypatch: pytest.MonkeyPatch) -> None:
    born = NOW - timedelta(hours=3)
    monkeypatch.setattr(strategy_mod, "uuid7_time", lambda intent, now: born)
    seed = border("i-u7", "BUY_YES", 52, owner=SEED)
    d = decide_take(view(fair(0.20), foreign=[(seed, NOW - timedelta(minutes=2))],
                         history=history((timedelta(minutes=2), 0.2))), P)
    assert d is not None and d.take is not None
    assert d.take.staleness.age_source == "uuid7" and d.take.staleness.age == timedelta(hours=3)
    assert d.take.staleness.result == "unknown_seen_before_start"  # born before our history


# --- R65: Take candidates hold ------------------------------------------------------------------


def test_take_needs_staleness() -> None:
    """A big gap alone is no Take proof: too young, or F never moved past the order -> check_mapping."""
    o = border("i-x", "BUY_YES", 60)
    young = view(fair(0.20), foreign=[(o, NOW - timedelta(minutes=5))],
                 history=history((timedelta(minutes=6), 0.70), (timedelta(0), 0.20)))
    d = decide_take(young, P)
    assert d is not None and d.code == "check_mapping" and d.take is not None
    assert d.take.staleness.result == "not_proven"
    never_right = view(fair(0.20), foreign=[(o, NOW - timedelta(minutes=30))],
                       history=history((timedelta(minutes=40), 0.30), (timedelta(0), 0.20)))
    d2 = decide_take(never_right, P)
    assert d2 is not None and d2.code == "check_mapping" and d2.take is not None
    assert d2.take.staleness.result == "not_proven" and d2.take.staleness.fair_at_first_seen == 0.30
    small = view(fair(0.20, u=0.05), foreign=[(border("i-s", "BUY_YES", 44), NOW - timedelta(hours=1))])
    assert decide_take(small, P) is None  # edge 24c - u 5c = 19c: not a candidate
    assert decide_take(view(None, foreign=[(o, NOW)]), P) is None


def test_take_candidate_holds() -> None:
    """A proven non-Seed candidate logs Hold take_path_off with its proof; never a Take, even with take_live."""
    ask = border("i-ask", "BUY_NO", 10, remaining=3.0)  # a YES ask at 10c, F now 45c
    v = view(fair(0.45), foreign=[(ask, NOW - timedelta(minutes=20))],
             history=history((timedelta(minutes=25), 0.08), (timedelta(0), 0.45)))
    for p in (P, dataclasses.replace(P, take_live=True)):
        out = STRAT.decide(v, p)
        assert all(d.kind != DecisionKind.TAKE for d in out)
        d = out[0]
        assert d.code == "take_path_off" and d.kind == DecisionKind.HOLD and d.take is not None
        # 3 shares at 10c cost USD 0.30: below the USD 1 unit, so the size is the cost (R129 units)
        assert d.take.side == "BUY_YES" and d.take.price == 100_000 and d.take.size == pytest.approx(0.30)
        assert d.take.staleness.result == "proven" and d.take.staleness.size_x_gap_usd == pytest.approx(3.0 * 0.35)
        r = record(d)
        assert (r["sp"], r["sxg"], r["tkn"]) == ("proven", 1.05, "first_seen")


def test_take_slot_priority() -> None:
    """Scene 4 priority: non-Seed proven (take_path_off) > non-Seed unproven (check_mapping) > venue_seed."""
    hist = history((timedelta(minutes=40), 0.70), (timedelta(0), 0.20))
    seed = (border("i-seed", "BUY_YES", 90, owner=SEED, remaining=9.0), NOW - timedelta(minutes=30))
    unproven = (border("i-young", "BUY_YES", 60), NOW - timedelta(minutes=2))
    proven = (border("i-stale", "BUY_YES", 55, remaining=0.5), NOW - timedelta(minutes=30))
    assert decide_take(view(fair(0.20), foreign=[seed], history=hist), P).code == "venue_seed"  # type: ignore[union-attr]
    d = decide_take(view(fair(0.20), foreign=[seed, unproven], history=hist), P)
    assert d is not None and d.code == "check_mapping" and d.take is not None and d.take.target == "i-young"
    d = decide_take(view(fair(0.20), foreign=[seed, unproven, proven], history=hist), P)
    assert d is not None and d.code == "take_path_off" and d.take is not None and d.take.target == "i-stale"
    # same rank: the larger size x gap first
    big = (border("i-big", "BUY_YES", 90, owner=SEED, remaining=9.0), NOW)
    small = (border("i-small", "BUY_YES", 90, owner=SEED, remaining=1.0), NOW)
    assert decide_take(view(fair(0.2), foreign=[small, big]), P).take.target == "i-big"  # type: ignore[union-attr]


def test_check_mapping_no_llm_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """R65: check_mapping reruns classify() on the cached reads in the MarketView; the RuleReader gets 0 calls."""
    reader = FakeRuleReader()

    def no_read(*a: object, **k: object) -> None:
        raise AssertionError("no rule read in decide()")

    monkeypatch.setattr(rules_mod.RuleBook, "get_or_read", no_read)
    venue, ref = recorded("prism_btc_dec16", "meta"), recorded("deribit_dec18")
    cls, _ = rules_mod.classify(venue, ref, P.max_gap_h)
    cached = IdentityResult(M, DERIBIT, cls, ("basis",), venue, ref, None, None)
    o = (border("i-x", "BUY_YES", 70), NOW - timedelta(minutes=1))
    d = decide_take(view(fair(0.20), (cached,), foreign=[o]), P)
    assert d is not None and d.code == "check_mapping"
    assert d.reason.startswith("mapping recheck: 1 cached reads, class unchanged")
    stored_same = dataclasses.replace(cached, match=MatchClass.SAME)  # the cached class no longer holds
    d2 = decide_take(view(fair(0.20), (stored_same,), foreign=[o]), P)
    assert d2 is not None and d2.reason.startswith("mapping recheck: 1 of 1 reads changed class")
    assert d2.clause is not None and d2.clause != DIP_CLAUSE
    assert reader.calls == []


# --- R23, R66: Reprice ---------------------------------------------------------------------------


def test_hysteresis_adverse_fast() -> None:
    """F moves 1c TOWARD our bid (adverse, < delta/2): reprice at once. 1c away: rest."""
    bid = own("i-1", "BUY_YES", 38, fair_at_quote=0.40)
    assert needs_reprice(bid, Micros(370_000), Prob(0.39), Prob(0.02), P, TICK)
    assert not needs_reprice(bid, Micros(390_000), Prob(0.41), Prob(0.02), P, TICK)
    ask = own("i-2", "BUY_NO", 42, fair_at_quote=0.40)
    assert needs_reprice(ask, Micros(430_000), Prob(0.41), Prob(0.02), P, TICK)
    assert not needs_reprice(ask, Micros(410_000), Prob(0.39), Prob(0.02), P, TICK)
    # beyond delta/2 either way
    assert needs_reprice(bid, Micros(400_000), Prob(0.42), Prob(0.02), P, TICK)
    # through decide(): the adverse move gives the Reprice cancel phase tagged with the lowest IntentId
    v = view(fair(0.39), own_orders=[own("i-9", "BUY_NO", 42, 0.40), bid])
    out = STRAT.decide(v, P)
    assert kinds(out) == [(DecisionKind.REPRICE, "reprice_cancel")]
    assert (out[0].reprice_phase, out[0].reprice_id, out[0].quote) == ("cancel", "i-1", None)
    away = STRAT.decide(view(fair(0.41), own_orders=[bid]), P)  # 1c away from the bid: it rests (no Reprice)
    assert kinds(away) == [(DecisionKind.QUOTE, "quote")]  # only the missing ask side is added
    assert away[0].quote is not None and away[0].quote.bid is None and away[0].quote.ask == 430_000
    # the same 1c move is toward a resting ask: that side is adverse, so the market reprices
    both = STRAT.decide(view(fair(0.41), own_orders=[own("i-9", "BUY_NO", 42, 0.40), bid]), P)
    assert kinds(both) == [(DecisionKind.REPRICE, "reprice_cancel")]


def test_no_subtick_reprice() -> None:
    bid = own("i-1", "BUY_YES", 38, fair_at_quote=0.40)
    assert not needs_reprice(bid, Micros(380_000), Prob(0.30), Prob(0.02), P, TICK)  # same rounded price
    assert not needs_reprice(bid, Micros(375_000), Prob(0.30), Prob(0.02), P, TICK)  # half a tick
    two_ticks = dataclasses.replace(P, reprice_min_ticks=2)
    assert not needs_reprice(bid, Micros(370_000), Prob(0.30), Prob(0.02), two_ticks, TICK)
    assert needs_reprice(bid, Micros(360_000), Prob(0.30), Prob(0.02), two_ticks, TICK)
    # F moved 4 mills: our 38c bid stays 38c -> Hold resting, no Reprice
    out = STRAT.decide(view(fair(0.404), own_orders=[bid, own("i-2", "BUY_NO", 42, 0.40)]), P)
    assert kinds(out) == [(DecisionKind.HOLD, "resting")]


def test_reprice_phases() -> None:
    pending = view(fair(0.30), own_orders=[own("i-1", "BUY_YES", 38, 0.40, OrderState.PENDING_CANCEL)],
                   repricing="cancel_pending", reprice_id="i-1")
    assert kinds(STRAT.decide(pending, P)) == [(DecisionKind.HOLD, "repricing")]
    ready = STRAT.decide(view(fair(0.30), repricing="ready", reprice_id="i-1"), P)
    assert kinds(ready) == [(DecisionKind.REPRICE, "reprice_place")]
    d = ready[0]
    assert (d.reprice_phase, d.reprice_id) == ("place", "i-1")
    assert d.quote is not None and (d.quote.bid, d.quote.ask) == (280_000, 320_000)
    ready_none = STRAT.decide(view(fair(0.5, u=0.5), repricing="ready", reprice_id="i-1"), P)
    assert kinds(ready_none) == [(DecisionKind.HOLD, "outside_tick_band")]
    assert ready_none[0].reprice_id is None
    other_cancel = view(fair(0.30), own_orders=[own("i-1", "BUY_YES", 28, 0.30, OrderState.PENDING_CANCEL)])
    assert kinds(STRAT.decide(other_cancel, P)) == [(DecisionKind.HOLD, "cancel_pending")]


def test_reprice_when_side_leaves() -> None:
    """Our resting ask now would cross a new foreign bid: the ask side is gone -> Reprice cancel."""
    v = view(fair(0.50), foreign=[(border("i-f", "BUY_YES", 53), NOW)],
             own_orders=[own("i-1", "BUY_YES", 48, 0.50), own("i-2", "BUY_NO", 52, 0.50)])
    out = STRAT.decide(v, P)
    assert kinds(out) == [(DecisionKind.HOLD, "would_cross"), (DecisionKind.REPRICE, "reprice_cancel")]


# --- R119: hedge line -----------------------------------------------------------------------------


def test_hedge_skipped_logged() -> None:
    hbar = view(fair(0.40, src=HBAR), (usable(HBAR),), inventory=0.6)
    out = STRAT.decide(hbar, P)
    assert out and all(d.reason.endswith("Hedge: skipped, below minimum (USD 2)") for d in out)
    assert str(record(out[0])["why"]).endswith("Hedge: skipped, below minimum (USD 2)")
    long_reason = view(fair(0.40, src=HBAR), (usable(HBAR),),
                       foreign=[(border("i-s", "BUY_YES", 90, owner=SEED), NOW)])
    for d in STRAT.decide(long_reason, P):  # a long why is cut before the hedge line, never the line
        assert str(record(d)["why"]).endswith("Hedge: skipped, below minimum (USD 2)")
    assert all("Hedge" not in d.reason for d in STRAT.decide(view(fair(0.40)), P))
    big = dataclasses.replace(P, hedge_min_usd=Usd(0.5))
    assert STRAT.decide(hbar, big)[0].reason.endswith("Hedge: skipped, no hedge venue")


# --- money properties (Hypothesis) --------------------------------------------------------------

orders = st.tuples(st.sampled_from(["BUY_YES", "BUY_NO"]), st.integers(1, 99), st.sampled_from([SEED, OTHER]),
                   st.floats(0.01, 50.0), st.integers(0, 3 * 86400))


@given(
    f=st.floats(0.0, 1.0), u=st.floats(0.0, 0.6), sigma=st.floats(0.0, 0.01), inv=st.floats(-1.0, 1.0),
    tick=st.sampled_from([1_000, 10_000, 50_000]), book=st.lists(orders, max_size=5),
    psi=st.sampled_from([0.0, 0.03]),
)
def test_decide_money_properties(
    f: float, u: float, sigma: float, inv: float, tick: int, book: list[tuple[str, int, str, float, int]],
    psi: float,
) -> None:
    """Never Take or Pull; at most one take-slot Hold; every quote side is on the grid inside [tick, 1 - tick],
    at least delta from the skewed center, bid < ask, and never crosses or touches a foreign order."""
    p: Policy = dataclasses.replace(P, psi=psi)
    foreign = [(border(f"i{i}", side, c, owner=who, remaining=size), NOW - timedelta(seconds=age))  # type: ignore[arg-type]
               for i, (side, c, who, size, age) in enumerate(book)]
    market = dataclasses.replace(PRISM, tick=Micros(tick))
    fp = fair(f, u=u, sigma=sigma)
    out = STRAT.decide(view(fp, foreign=foreign, inventory=inv, market=market, history=history((timedelta(0), f))),
                       p)
    assert out and all(d.kind not in (DecisionKind.TAKE, DecisionKind.PULL) for d in out)
    assert sum(d.code in ("venue_seed", "take_path_off", "check_mapping") for d in out) <= 1
    bids = [o.price for o, _ in foreign if o.side == "BUY_YES"]
    asks = [MICROS_PER_UNIT - o.price for o, _ in foreign if o.side == "BUY_NO"]
    for d in out:
        if d.take is not None:
            assert d.kind == DecisionKind.HOLD and d.quote is None
        if d.quote is None:
            continue
        assert d.delta is not None and d.delta >= p.delta_min
        center = f - psi * inv
        for side, x in (("bid", d.quote.bid), ("ask", d.quote.ask)):
            if x is None:
                continue
            assert x % tick == 0 and tick <= x <= MICROS_PER_UNIT - tick
            if side == "bid":
                assert x <= round((center - d.delta) * MICROS_PER_UNIT) and f >= 0.05
                assert not asks or x < min(asks)
            else:
                assert x >= round((center + d.delta) * MICROS_PER_UNIT) and f <= 0.95
                assert not bids or x > max(bids)
        if d.quote.bid is not None and d.quote.ask is not None:
            assert d.quote.bid < d.quote.ask


@given(st.integers(1, 99), st.floats(0.0, 1.0), st.floats(0.0, 1.0), st.floats(0.005, 0.3),
       st.sampled_from(["BUY_YES", "BUY_NO"]))
def test_needs_reprice_never_subtick(old_c: int, f0: float, f1: float, delta: float, side: str) -> None:
    """Money property (R66): a new price within one tick of the old one never reprices, whatever F does."""
    o = own("i-1", side, old_c, f0)  # type: ignore[arg-type]
    old_yes = old_c * 10_000
    for new in (old_yes, old_yes + 9_999, old_yes - 9_999):
        assert not needs_reprice(o, Micros(new), Prob(f1), Prob(delta), P, TICK)


def test_strategy_no_stub_and_factory() -> None:
    assert not hasattr(strategy_mod, "STUB")
    assert isinstance(strategy_mod.make_strategy(P), MercatrixStrategy)
    assert json.dumps(record(STRAT.decide(view(fair(0.4)), P)[0]))  # encodable


def test_decide_ages_u() -> None:
    """decide() widens u by the age of F (the one u_at_age formula): a 10 min old F quotes wider."""
    fresh = STRAT.decide(view(fair(0.40, u=0.01)), P)[0]
    old = STRAT.decide(view(fair(0.40, u=0.01, at=NOW - timedelta(minutes=10))), P)[0]
    assert fresh.u == pytest.approx(0.01)
    assert old.u is not None and old.u > 0.01 + 0.008  # floor rate x sqrt(600 s)
    assert old.quote is not None and fresh.quote is not None
    assert old.quote.bid is not None and fresh.quote.bid is not None and old.quote.bid <= fresh.quote.bid


def test_scene_4_shape_at_decide() -> None:
    """Scene 4 at the decide() seam (BTC F about 1c, Seed bid 52c): venue_seed Hold, then the ask's would_cross
    Hold, then the bid's outside_tick_band Hold; each side that cannot quote has its own record."""
    seed = border("i-seed", "BUY_YES", 52, owner=SEED, remaining=4.0)
    out = STRAT.decide(view(fair(0.012, u=0.03), (usable(), rejected()), foreign=[(seed, NOW)]), P)
    assert kinds(out) == [(DecisionKind.HOLD, "venue_seed"), (DecisionKind.HOLD, "would_cross"),
                          (DecisionKind.HOLD, "outside_tick_band")]


def test_f_from_a_now_rejected_reference_is_not_quoted() -> None:
    """R60: a reference that is now Rejected adds nothing, also through the last F kept in the PriceBook."""
    out = STRAT.decide(view(fair(0.80, src=DIP), (usable(), rejected())), P)
    assert kinds(out) == [(DecisionKind.HOLD, "no_fair_price")]
    assert out[0].quote is None and out[0].fair is None


def test_missing_side_quoted_again() -> None:
    """R10/R63: a side dropped earlier (would_cross, band) comes back when legal; only the missing side is sent."""
    out = STRAT.decide(view(fair(0.50), own_orders=[own("i-ask", "BUY_NO", 52, 0.50)]), P)
    assert kinds(out) == [(DecisionKind.QUOTE, "quote")]
    q = out[0].quote
    assert q is not None and (q.bid, q.ask) == (480_000, None)
    both = STRAT.decide(view(fair(0.50), own_orders=[own("i-ask", "BUY_NO", 52, 0.50),
                                                     own("i-bid", "BUY_YES", 48, 0.50)]), P)
    assert kinds(both) == [(DecisionKind.HOLD, "resting")]
    assert "bid 48c ask 52c" in both[0].reason


def test_ready_waits_for_any_pending_cancel() -> None:
    """R23: no new place on a market while any of its orders is PENDING_CANCEL, also at `ready`."""
    v = view(fair(0.50), own_orders=[own("i-9", "BUY_YES", 45, 0.50, OrderState.PENDING_CANCEL)],
             repricing="ready", reprice_id="i-1")
    assert kinds(STRAT.decide(v, P)) == [(DecisionKind.HOLD, "cancel_pending")]


def test_band_edges() -> None:
    """R12 edges: F exactly 5c keeps the bid, exactly 95c keeps the ask; a price exactly at tick or 1 - tick is
    legal."""
    at_lo = quote_prices(fair(0.05), Prob(0.02), Usd(0.0), P, TICK)
    assert at_lo is not None and at_lo.bid == 30_000
    at_hi = quote_prices(fair(0.95), Prob(0.02), Usd(0.0), P, TICK)
    assert at_hi is not None and at_hi.ask == 970_000
    edge_bid = quote_prices(fair(0.06), Prob(0.05), Usd(0.0), P, TICK)
    assert edge_bid is not None and edge_bid.bid == 10_000
    edge_ask = quote_prices(fair(0.94), Prob(0.05), Usd(0.0), P, TICK)
    assert edge_ask is not None and edge_ask.ask == 990_000


def test_tiny_delta_still_bid_below_ask() -> None:
    q = quote_prices(fair(0.50), Prob(1e-9), Usd(0.0), P, TICK)
    assert q is not None and (q.bid, q.ask) == (500_000, 510_000)


def test_take_age_boundary_and_tie_break() -> None:
    """Exactly take_min_order_age old is old enough (>=); equal rank and size x gap -> the smaller IntentId."""
    o = border("i-x", "BUY_YES", 60)
    hist = history((timedelta(minutes=11), 0.70), (timedelta(0), 0.20))
    d = decide_take(view(fair(0.20), foreign=[(o, NOW - P.take_min_order_age)], history=hist), P)
    assert d is not None and d.code == "take_path_off"
    a = (border("i-b", "BUY_YES", 90, owner=SEED), NOW)
    b = (border("i-a", "BUY_YES", 90, owner=SEED), NOW)
    assert decide_take(view(fair(0.2), foreign=[a, b]), P).take.target == "i-a"  # type: ignore[union-attr]
    assert decide_take(view(fair(0.2), foreign=[b, a]), P).take.target == "i-a"  # type: ignore[union-attr]


def test_hedge_line_survives_long_reason() -> None:
    d = Decision(M, DecisionKind.HOLD, "c", "z" * 300, None, None, None, None, None, None, None)
    out = strategy_mod._with_hedge(d, "Hedge: skipped, below minimum (USD 2)")
    assert len(out.reason.encode()) <= 120 and out.reason.endswith("; Hedge: skipped, below minimum (USD 2)")
    assert str(record(out)["why"]).endswith("Hedge: skipped, below minimum (USD 2)")


def test_live_order_cancelled_when_side_has_no_legal_price() -> None:
    """H1 (R66, R12, R10): a live order on a side with no legal new price is cancelled (Reprice cancel phase, no
    new order), and the Hold reason stays on the record. Hummingbot pure market making also cancels orders that
    leave their refresh tolerance."""
    bid = own("i-a", "BUY_YES", 50, 0.52)
    # band: F falls to 3c (no bid allowed), the new ask 5c would touch a foreign 6c bid: no side at all
    out = STRAT.decide(view(fair(0.03, u=0.005), own_orders=[bid],
                            foreign=[(border("f-1", "BUY_YES", 6), NOW - timedelta(minutes=1))]), P)
    cancels = [d for d in out if d.kind == DecisionKind.REPRICE]
    assert [(d.reprice_phase, d.reprice_id, d.quote) for d in cancels] == [("cancel", "i-a", None)]
    assert any(d.code == "would_cross" for d in out)
    assert "outside_tick_band" in cancels[0].reason or "tick band" in cancels[0].reason
    # no side fits the tick band at all (u 0.7): the 50c bid is cancelled, the reason names the band
    out2 = STRAT.decide(view(fair(0.30, u=0.70), own_orders=[bid]), P)
    assert kinds(out2) == [(DecisionKind.REPRICE, "reprice_cancel")]
    assert out2[0].reprice_id == "i-a" and out2[0].quote is None and "tick band" in out2[0].reason
    # without live orders the same view is a plain Hold (nothing to cancel)
    assert kinds(STRAT.decide(view(fair(0.30, u=0.70)), P)) == [(DecisionKind.HOLD, "outside_tick_band")]


@given(
    f=st.floats(0.0, 1.0), u=st.floats(0.0, 0.8), book=st.lists(orders, max_size=4),
    mine=st.lists(st.tuples(st.sampled_from(["BUY_YES", "BUY_NO"]), st.integers(1, 99)), min_size=1, max_size=2,
                  unique_by=lambda t: t[0]),
)
def test_no_live_order_rests_on_an_illegal_side(
    f: float, u: float, book: list[tuple[str, int, str, float, int]], mine: list[tuple[str, int]]
) -> None:
    """Property (H1): after decide(), a live order on a side that has no legal price at the current F is always
    in a Reprice cancel; decide() never leaves it resting silently."""
    foreign = [(border(f"i{i}", side, c, owner=who, remaining=size), NOW - timedelta(seconds=age))  # type: ignore[arg-type]
               for i, (side, c, who, size, age) in enumerate(book)]
    own_orders = [own(f"o{i}", side, c, 0.5) for i, (side, c) in enumerate(mine)]  # type: ignore[arg-type]
    v = view(fair(f, u=u), foreign=foreign, own_orders=own_orders)
    out = STRAT.decide(v, P)
    probe = STRAT.decide(view(fair(f, u=u), foreign=foreign), P)  # the legal sides at F with no own orders
    sides = {"BUY_YES": any(d.quote is not None and d.quote.bid is not None for d in probe),
             "BUY_NO": any(d.quote is not None and d.quote.ask is not None for d in probe)}
    if any(not sides[o.side] for o in own_orders):
        assert any(d.kind == DecisionKind.REPRICE and d.reprice_phase == "cancel" for d in out), kinds(out)


def test_hedge_line_survives_escape_heavy_reason() -> None:
    d = Decision(M, DecisionKind.HOLD, "c", '"\\' * 150, None, None, None, None, None, None, None)
    out = strategy_mod._with_hedge(d, "Hedge: skipped, below minimum (USD 2)")
    assert str(record(out)["why"]).endswith("Hedge: skipped, below minimum (USD 2)")


# --- R134: one exit step; no live order rests without a current legal quote -------------------


def _cancel_of(out: Sequence[Decision]) -> list[Decision]:
    return [d for d in out if d.reprice_phase == "cancel"]


def test_refuse_cancels_live_orders() -> None:
    """R134: a Refuse (here rejected_reference) carries the cancel of the live orders: one decision, one record."""
    bid = own("i-a", "BUY_YES", 50, 0.52)
    out = STRAT.decide(view(fair(0.40), (rejected(),), own_orders=[bid, own("i-b", "BUY_NO", 56, 0.52)]), P)
    assert len(out) == 1
    d = out[0]
    assert (d.kind, d.code, d.reprice_phase, d.reprice_id) == (DecisionKind.REFUSE, "rejected_reference", "cancel",
                                                              "i-a")
    assert "cancel" in d.reason and d.quote is None
    r = record(d)
    assert (r["k"], r["rph"], r["rid"]) == ("refuse", "cancel", "i-a")
    out2 = STRAT.decide(view(None, own_orders=[bid]), P)  # no finite F: Refuse no_usable_reference + cancel
    assert [(d.kind, d.code, d.reprice_phase) for d in out2] == [(DecisionKind.REFUSE, "no_usable_reference",
                                                                  "cancel")]


def test_no_fair_price_cancels_live_orders() -> None:
    out = STRAT.decide(view(fair(0.40, src=DIP), (usable(), rejected()), own_orders=[own("i-a", "BUY_YES", 38, 0.4)]),
                       P)
    assert [(d.kind, d.code, d.reprice_phase, d.reprice_id) for d in out] == [
        (DecisionKind.HOLD, "no_fair_price", "cancel", "i-a")]


def test_bad_tick_cancels_live_orders() -> None:
    bad = dataclasses.replace(PRISM, tick=Micros(30_000))
    out = STRAT.decide(view(fair(0.40), own_orders=[own("i-a", "BUY_YES", 38, 0.4)], market=bad), P)
    assert [(d.kind, d.code, d.reprice_phase, d.reprice_id) for d in out] == [
        (DecisionKind.HOLD, "bad_tick", "cancel", "i-a")]


def test_no_cancel_without_live_orders() -> None:
    for v in (view(fair(0.40), (rejected(),)), view(None), view(fair(0.4), market=dataclasses.replace(PRISM, tick=Micros(0)))):
        assert _cancel_of(STRAT.decide(v, P)) == []


def test_pending_cancel_not_cancelled_twice() -> None:
    """R134(b): an order already PENDING_CANCEL gets no second cancel; the next live order carries the tag."""
    pending = own("i-a", "BUY_YES", 50, 0.52, OrderState.PENDING_CANCEL)
    out = STRAT.decide(view(None, own_orders=[pending]), P)
    assert _cancel_of(out) == [] and [d.code for d in out] == ["no_usable_reference"]
    out2 = STRAT.decide(view(None, own_orders=[pending, own("i-b", "BUY_NO", 56, 0.52)]), P)
    assert [(d.reprice_phase, d.reprice_id) for d in out2] == [("cancel", "i-b")]


def test_failed_cancel_in_exit_step_no_raise() -> None:
    """R134(c): an order whose cancels failed before (cancel_sends at the resend limit, still OPEN) never makes the
    exit step raise; it is cancelled again, and the ledger's cancel_not_working path (R106) owns the rest."""
    stuck = dataclasses.replace(own("i-a", "BUY_YES", 50, 0.52), cancel_sends=P.cancel_resend_max,
                                cancel_sent_at=NOW - timedelta(minutes=5))
    out = STRAT.decide(view(None, own_orders=[stuck]), P)
    assert [(d.kind, d.reprice_phase, d.reprice_id) for d in out] == [(DecisionKind.REFUSE, "cancel", "i-a")]


fair_or_none = st.one_of(st.none(), st.floats(0.0, 1.0))


@given(
    f=fair_or_none, u=st.floats(0.0, 0.8), book=st.lists(orders, max_size=3),
    mine=st.lists(st.tuples(st.sampled_from(["BUY_YES", "BUY_NO"]), st.integers(1, 99),
                            st.sampled_from([OrderState.OPEN, OrderState.PARTIAL, OrderState.PENDING_CANCEL])),
                  min_size=1, max_size=2, unique_by=lambda t: t[0]),
    ident_kind=st.sampled_from(["usable", "rejected", "gate", "stale_source"]),
    tick=st.sampled_from([10_000, 30_000, 0]),
    repricing=st.sampled_from(["none", "ready", "cancel_pending"]),
)
def test_no_live_order_rests_without_legal_quote(
    f: float | None, u: float, book: list[tuple[str, int, str, float, int]],
    mine: list[tuple[str, int, OrderState]], ident_kind: str, tick: int, repricing: str,
) -> None:
    """R134 property: after decide(), on every path, a live order (not already PENDING_CANCEL) rests only on a
    side that has a legal quote at the current F; else the market's decisions carry a cancel."""
    foreign = [(border(f"i{i}", side, c, owner=who, remaining=size), NOW - timedelta(seconds=age))  # type: ignore[arg-type]
               for i, (side, c, who, size, age) in enumerate(book)]
    own_orders = [own(f"o{i}", side, c, 0.5, state) for i, (side, c, state) in enumerate(mine)]  # type: ignore[arg-type]
    identity = {"usable": (usable(),), "rejected": (rejected(),),
                "gate": (IdentityResult(M, None, MatchClass.DIFFERENT, ("llm_fail",), None, None, None, None),),
                "stale_source": (usable(),)}[ident_kind]
    fp = None if f is None else fair(f, u=u, src=DIP if ident_kind == "stale_source" else DERIBIT)
    market = dataclasses.replace(PRISM, tick=Micros(tick))
    out = STRAT.decide(view(fp, identity, foreign=foreign, own_orders=own_orders, repricing=repricing,  # type: ignore[arg-type]
                            reprice_id="o9" if repricing != "none" else None, market=market), P)
    probe = STRAT.decide(view(fp, identity, foreign=foreign, market=market), P)  # legal sides with no own orders
    legal = {"BUY_YES": any(d.quote is not None and d.quote.bid is not None for d in probe),
             "BUY_NO": any(d.quote is not None and d.quote.ask is not None for d in probe)}
    exposed = [o for o in own_orders if o.state != OrderState.PENDING_CANCEL and not legal[o.side]]
    if exposed:
        assert _cancel_of(out), kinds(out)
    assert len(_cancel_of(out)) <= 1  # one decision carries the cancel (R134 d)
    for d in _cancel_of(out):
        assert d.reprice_id is not None and d.reprice_id in {o.intent for o in own_orders
                                                            if o.state != OrderState.PENDING_CANCEL}


def test_side_resume_blocks_requote() -> None:
    """R134(a): after an R134 cancel a side is quoted again only when quotable for stale_resume_ticks in a row
    (MarketView.side_resume, filled from the RiskGate); a side missing from the dict has no recent cancel."""
    assert P.stale_resume_ticks == 3
    for count, bid in ((0, None), (2, None), (3, 480_000)):
        out = STRAT.decide(view(fair(0.50), side_resume={"BUY_YES": count}), P)
        q = out[-1].quote
        assert q is not None and q.bid == bid and q.ask == 520_000, (count, kinds(out))
    blocked = STRAT.decide(view(fair(0.50), side_resume={"BUY_YES": 0, "BUY_NO": 1}), P)
    assert [d.code for d in blocked] == ["resume_wait"] and blocked[0].quote is None
    assert "resume" in blocked[0].reason


# --- gate-09 Sonnet test gaps (each test kills one named mutant) ----------------------------


def test_half_spread_uses_aged_u() -> None:
    """F 1 h old, u 0.005: aged u = 0.005 + 0.02 (u_age_rate_min x sqrt(1 h)) -> delta 0.025, bid 47c."""
    out = STRAT.decide(view(fair(0.50, u=0.005, at=NOW - timedelta(hours=1))), P)
    d = out[-1]
    assert d.delta == pytest.approx(0.025) and d.quote is not None and d.quote.bid == 470_000


def test_decide_take_uses_aged_u() -> None:
    """Gap 0.215 with F 1 h old: aged u 0.025 -> edge - u = 0.19, not a candidate (unaged it would be 0.21)."""
    o = (border("i-x", "BUY_YES", 41.5), NOW - timedelta(hours=2))
    assert decide_take(view(fair(0.20, u=0.005, at=NOW - timedelta(hours=1)), foreign=[o]), P) is None
    assert decide_take(view(fair(0.20, u=0.005), foreign=[o]), P) is not None  # fresh F: a candidate


def test_no_false_would_cross() -> None:
    """R10: a foreign YES ask above our ask (BUY_NO at 40c = YES 60c) and a foreign bid below our bid cross nothing."""
    out = STRAT.decide(view(fair(0.50), foreign=[(border("i-a", "BUY_NO", 60), NOW),
                                                 (border("i-b", "BUY_YES", 40), NOW)]), P)
    assert kinds(out) == [(DecisionKind.QUOTE, "quote")]
    assert out[0].quote is not None and (out[0].quote.bid, out[0].quote.ask) == (480_000, 520_000)


def test_side_mapping_keeps_legal_bid() -> None:
    """F 97c (ask dropped by the band): our live 95c bid matches the new bid, so it rests (no cancel)."""
    out = STRAT.decide(view(fair(0.97), own_orders=[own("i-a", "BUY_YES", 95, 0.97)]), P)
    assert _cancel_of(out) == [] and kinds(out) == [(DecisionKind.HOLD, "resting")]


def test_tick_edges_reachable_with_skew() -> None:
    """R12: ask == tick and bid == 1 - tick are legal prices (reached with psi > 0 and inventory)."""
    p = dataclasses.replace(P, psi=0.04)
    low = quote_prices(fair(0.03), Prob(0.02), Usd(1.0), p, TICK)
    assert low is not None and (low.bid, low.ask) == (None, 10_000)
    high = quote_prices(fair(0.97), Prob(0.02), Usd(-1.0), p, TICK)
    assert high is not None and (high.bid, high.ask) == (990_000, None)


@pytest.mark.parametrize(("side", "yes_c"), [("BUY_YES", 60), ("BUY_NO", 10)])
def test_staleness_tie_counts_as_moved(side: Side, yes_c: int) -> None:
    """ff == the order's YES price: the order was at F when first seen, then F moved past it -> proven."""
    o = border("i-t", side, yes_c)
    f_now = 0.20 if side == "BUY_YES" else 0.45
    hist = history((timedelta(minutes=30), yes_c / 100), (timedelta(0), f_now))
    d = decide_take(view(fair(f_now), foreign=[(o, NOW - timedelta(minutes=30))], history=hist), P)
    assert d is not None and d.code == "take_path_off" and d.take is not None
    assert d.take.staleness.fair_at_first_seen == yes_c / 100


def test_hedge_uses_abs_inventory() -> None:
    short = view(fair(0.40, src=HBAR), (usable(HBAR),), inventory=-5.0)
    assert STRAT.decide(short, P)[0].reason.endswith("Hedge: skipped, no hedge venue")


def test_f_with_empty_sources_holds() -> None:
    f = dataclasses.replace(fair(0.40), sources=())
    assert kinds(STRAT.decide(view(f), P)) == [(DecisionKind.HOLD, "no_fair_price")]


# --- R135: Fed side unproven ------------------------------------------------------------------


def test_fed_unproven_side_holds() -> None:
    """R135: which Prism Fed outcome is YES is not proven [H]: the Fed market (known by its Polymarket FED_SLUG
    reference) gets Hold fed_side_unproven and no quote; R134's exit step still cancels a live order on it."""
    from mercatrix.feeds.keys import FED_SLUG

    fed = RefKey("polymarket", FED_SLUG, None)
    ids = (usable(fed, MatchClass.SAME),)
    out = STRAT.decide(view(fair(0.97, src=fed), ids), P)
    assert kinds(out) == [(DecisionKind.HOLD, "fed_side_unproven")] and out[0].quote is None
    with_live = STRAT.decide(view(fair(0.97, src=fed), ids, own_orders=[own("i-f", "BUY_YES", 95, 0.97)]), P)
    assert [(d.code, d.reprice_phase, d.reprice_id) for d in with_live] == [("fed_side_unproven", "cancel", "i-f")]
    # a market that is not the Fed market is unchanged
    assert kinds(STRAT.decide(view(fair(0.50)), P)) == [(DecisionKind.QUOTE, "quote")]


def test_fed_kalshi_adjustable_ref_is_fed_different_is_not() -> None:
    """F-07k-2 (R135): a Kalshi H0 reference that is ADJUSTABLE (the complement mapping) counts as a Fed ref and the
    market Holds fed_side_unproven; the same ref as DIFFERENT never does (a rejected ref is not a Fed ref)."""
    from mercatrix.feeds.keys import KALSHI_FED_H0

    k = RefKey("kalshi", KALSHI_FED_H0, None)
    adj = STRAT.decide(view(fair(0.97, src=k), (usable(k, MatchClass.ADJUSTABLE),)), P)
    assert kinds(adj) == [(DecisionKind.HOLD, "fed_side_unproven")] and adj[0].quote is None
    diff = IdentityResult(M, k, MatchClass.DIFFERENT, ("clause",), None, None, None, None)
    out = STRAT.decide(view(fair(0.50), (usable(), diff)), P)
    assert kinds(out) == [(DecisionKind.QUOTE, "quote")]


def test_strategy_imports_no_network_module() -> None:
    """ADR 0001, R62: strategy.py imports no module that itself imports httpx (or another network client); the shared
    reference keys come from the pure feeds.keys module."""
    import importlib.util

    tree = ast.parse(Path(strategy_mod.__file__).read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for name in sorted(m for m in mods if m.startswith("mercatrix")):
        spec = importlib.util.find_spec(name)
        assert spec is not None and spec.origin is not None, name
        sub = ast.parse(Path(spec.origin).read_text())
        used = {n.module for n in ast.walk(sub) if isinstance(n, ast.ImportFrom) and n.module}
        used |= {a.name for n in ast.walk(sub) if isinstance(n, ast.Import) for a in n.names}
        assert not {u.split(".")[0] for u in used} & {"httpx", "requests", "socket", "urllib", "anthropic"}, name


def _named(orders: Sequence[OwnOrder]) -> list[str]:
    """The `bid Xc` / `ask Yc` name of each order (the YES price), as the record writes it."""
    return [f"{'bid' if o.side == 'BUY_YES' else 'ask'} {yes_price(o.side, o.price) / 10_000:g}c" for o in orders]


def test_cancel_record_names_all_cancelled() -> None:
    """F3 (gate 09, controller condition): a Reprice or an R134 cancel cancels EVERY live order of the market that is
    not already PENDING_CANCEL (the executor sends cancel_all_ids and skips PENDING_CANCEL), also on a legal side.
    The ENCODED record names each of them after the 120 B `why` cut, with escape-heavy text and the hedge line in
    play; when they cannot all fit, the why ends with "+N more" with the right N. No silent drops."""
    evil = '"\\é€' * 60  # quotes, backslashes, non-ASCII: 2+2+2+3 encoded bytes per 4 characters
    # the most one market holds: a live bid and ask, plus a bid and an ask already PENDING_CANCEL (no 2nd cancel)
    live = [own("i-1", "BUY_YES", 38, 0.40), own("i-2", "BUY_NO", 52, 0.40)]
    pending = [own("i-0", "BUY_YES", 33, 0.40, OrderState.PENDING_CANCEL),
               own("i-3", "BUY_NO", 57, 0.40, OrderState.PENDING_CANCEL)]
    cases = {
        # Reprice: only the bid moved (F 40c -> 30c); the ask 52c is cancelled too
        "reprice": STRAT.decide(view(fair(0.30), own_orders=live), P),
        "reprice_hedge": STRAT.decide(view(fair(0.30, src=HBAR), (usable(HBAR),), own_orders=live, inventory=0.6), P),
        # R134: Refuse with a pending cancel beside the live orders
        "refuse": STRAT.decide(view(None, own_orders=[*pending, *live]), P),
        "refuse_hedge": STRAT.decide(view(None, (usable(HBAR),), own_orders=[*pending, *live], inventory=0.6), P),
    }
    for name, out in cases.items():
        cancel = [d for d in out if d.reprice_phase == "cancel"]
        assert len(cancel) == 1, name
        why = str(record(cancel[0])["why"])
        assert encoded_len(why) <= 120, name
        for n in _named(live):
            assert n in why, (name, n, why)
        for n in _named(pending):
            assert n not in why, (name, n, why)  # not sent again (R134 b), so not named
    # the R134 exit step with an escape-heavy reason and the hedge: the names survive the cut
    hold = Decision(M, DecisionKind.HOLD, "would_cross", evil, None, None, None, None, None, None, None)
    for hedge in (None, "Hedge: skipped, below minimum (USD 2)"):
        ex = strategy_mod._exit_step(view(fair(0.40), own_orders=[*pending, *live]), [hold], Micros(380_000), None)
        d = strategy_mod._finish(view(fair(0.40), own_orders=[*pending, *live]), ex[0], hedge)
        why = str(record(d)["why"])
        assert encoded_len(why) <= 120 and all(n in why for n in _named(live)), why
        assert why.startswith("cancelled ") and (hedge is None or why.endswith(hedge))
    # more live orders than fit in 120 B: the why names what fits and ends with "+N more", N right
    many = [own(f"i-{k:02d}", "BUY_YES" if k % 2 else "BUY_NO", 10 + k * 3, 0.40) for k in range(24)]
    big = Decision(M, DecisionKind.HOLD, "would_cross", evil, None, None, None, None, None, None, None)
    v = view(fair(0.40), own_orders=many)
    for hedge in (None, "Hedge: skipped, below minimum (USD 2)"):
        d = strategy_mod._finish(v, strategy_mod._exit_step(v, [big], None, None)[0], hedge)
        why = str(record(d)["why"])
        assert encoded_len(why) <= 120
        names = _named(sorted(many, key=lambda o: o.intent))
        shown = [n for n in names if n in why]
        m = re.search(r", \+(\d+) more$", why)
        assert m is not None, why
        assert int(m.group(1)) == len(many) - len(shown) > 0
        assert shown == names[: len(shown)]  # in IntentId order, none skipped in between


def test_cancel_why_drops_hedge_before_names() -> None:
    """Gate 10 F3: when the names and the hedge do not fit in 120 B together, the hedge goes first; names give way
    ("+N more") only when the names alone do not fit."""
    hedge = "Hedge: skipped, below minimum (USD 2)"
    ten = [own(f"i-{k:02d}", "BUY_YES" if k % 2 else "BUY_NO", 10 + k * 3, 0.40) for k in range(10)]
    v = view(fair(0.40), own_orders=ten)
    hold = Decision(M, DecisionKind.HOLD, "would_cross", "x" * 50, None, None, None, None, None, None, None)
    d = strategy_mod._finish(v, strategy_mod._exit_step(v, [hold], None, None)[0], hedge)
    why = str(record(d)["why"])
    names = _named(sorted(ten, key=lambda o: o.intent))
    assert encoded_len("cancelled " + ", ".join(names)) <= 120 < encoded_len("cancelled " + ", ".join(names)) + 2 + len(hedge)
    assert all(n in why for n in names) and "more" not in why and hedge not in why
