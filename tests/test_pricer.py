"""Pricer (ticket 9): F from SAME/ADJUSTABLE references only, u terms, no depth weighting, F history,
record extras (R60, R87, R96, R117, R118)."""

from __future__ import annotations

import dataclasses
import json
import math
from datetime import UTC, datetime, timedelta

import pytest
from conftest import PAPER_POLICY
from hypothesis import given
from hypothesis import strategies as st

from mercatrix import pricer
from mercatrix.domain import (
    Decision,
    DecisionKind,
    FairPrice,
    IdentityResult,
    IntentId,
    MarketId,
    MatchClass,
    Micros,
    Prob,
    QuotePair,
    RefKey,
    RefQuote,
    StalenessProof,
    TakeOrder,
    TextHash,
    Usd,
)
from mercatrix.feeds.keys import dated_key, key_text, record_ref
from mercatrix.policy import load_policy
from mercatrix.pricer import (
    PriceBook,
    fair_price,
    record_extras,
    u_at_age,
)
from mercatrix.records import encode

P, _ = load_policy(str(PAPER_POLICY))
SIGMA_F_FLOOR = P.sigma_f_floor / 60.0  # Policy: per sqrt(hour); FairPrice.sigma_f: per sqrt(second)
AGE_RATE_MIN = P.u_age_rate_min / 60.0
ADJUSTABLE_BASIS_U = P.adjustable_basis_u
ONE_SOURCE_U = P.one_source_u
T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
M = MarketId("m-hbar")
TARGET = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
HBAR = dated_key(RefKey("price_model:HBAR", "HBAR-USD", "0.25"), TARGET)
DERIBIT = dated_key(RefKey("deribit", "BTC-18DEC26-60000-C", "60000"), TARGET)
POLY = RefKey("polymarket", "fed-decision-in-december", None)
POLY2 = RefKey("polymarket", "fed-second-market", None)
DIP = RefKey("polymarket", "will-bitcoin-dip-to-60k-in-december-2026", None)


def ident(key: RefKey | None, match: MatchClass, market: MarketId = M, why: str = "r",
          vh: str | None = None, rh: str | None = None) -> IdentityResult:
    return IdentityResult(market, key, match, (why,), None, None,
                          TextHash(vh) if vh else None, TextHash(rh) if rh else None)


def quote(key: RefKey, prob: float, depth: float = 500.0, age_s: float = 0.0, model_u: float | None = None
          ) -> RefQuote:
    return RefQuote(key, Prob(prob), Usd(depth), T0 - timedelta(seconds=age_s), None, "local",
                    model_u=Prob(model_u) if model_u is not None else None)


# --- R117: the two u parts --------------------------------------------------------------------


def test_model_u_has_no_age_term() -> None:
    """Same quote at age 0 and 600 s: model_u unchanged, total u from the pricer larger (R117)."""
    q0 = quote(HBAR, 0.40, depth=0.0, age_s=0.0, model_u=0.03)
    q600 = quote(HBAR, 0.40, depth=0.0, age_s=600.0, model_u=0.03)
    ids = [ident(HBAR, MatchClass.ADJUSTABLE)]
    f0 = fair_price(M, ids, [q0], None, T0, P)
    f600 = fair_price(M, ids, [q600], None, T0, P)
    assert f0 is not None and f600 is not None
    assert q0.model_u == q600.model_u == 0.03
    assert f600.u > f0.u
    assert f0.u == pytest.approx(0.03 + ONE_SOURCE_U)  # age 0: model_u + one-source, no age term
    assert f600.u == pytest.approx(0.03 + AGE_RATE_MIN * math.sqrt(600.0) + ONE_SOURCE_U)


def test_model_u_none_adds_nothing() -> None:
    """A Deribit quote (model_u None) at age 0: u has no model term; SAME adds no basis either."""
    ids = [ident(DERIBIT, MatchClass.SAME, market=M)]
    f = fair_price(M, ids, [quote(DERIBIT, 0.37)], None, T0, P)
    assert f is not None and f.u == pytest.approx(ONE_SOURCE_U)
    adj = fair_price(M, [ident(DERIBIT, MatchClass.ADJUSTABLE)], [quote(DERIBIT, 0.37)], None, T0, P)
    assert adj is not None and adj.u == pytest.approx(ONE_SOURCE_U + ADJUSTABLE_BASIS_U)


def test_u_at_age_same_formula_as_pricer() -> None:
    """R96/R117: RiskGate's u(age) and the pricer's quote widening are one formula (no drift)."""
    f = FairPrice(M, Prob(0.4), Prob(0.03), 0.002, (HBAR,), T0)
    for age in (0.0, 1.0, 600.0, 3 * 3600.0):
        assert u_at_age(f, age, P) == pytest.approx(min(1.0, 0.03 + 0.002 * math.sqrt(age)))
    assert u_at_age(f, 0.0, P) == f.u
    assert u_at_age(f, 10_800.0, P) > u_at_age(f, 600.0, P)
    assert u_at_age(FairPrice(M, Prob(0.4), Prob(0.9), 0.5, (HBAR,), T0), 1e6, P) == 1.0
    # a sigma below the floor ages at the floor rate
    low = FairPrice(M, Prob(0.4), Prob(0.03), 0.0, (HBAR,), T0)
    assert u_at_age(low, 900.0, P) == pytest.approx(0.03 + AGE_RATE_MIN * 30.0)


# --- R117: no depth weighting ------------------------------------------------------------------


def test_price_model_depth_zero_gives_f() -> None:
    """A Price model quote with depth_usd 0.0 still gives F (no depth weighting)."""
    f = fair_price(M, [ident(HBAR, MatchClass.ADJUSTABLE)], [quote(HBAR, 0.62, depth=0.0, model_u=0.04)], None, T0, P)
    assert f is not None and f.fair == pytest.approx(0.62) and f.sources == (HBAR,)


def test_depth_never_weights_f() -> None:
    ids = [ident(POLY, MatchClass.SAME), ident(POLY2, MatchClass.SAME)]
    a = fair_price(M, ids, [quote(POLY, 0.40, depth=0.0), quote(POLY2, 0.44, depth=0.0)], None, T0, P)
    b = fair_price(M, ids, [quote(POLY, 0.40, depth=1e6), quote(POLY2, 0.44, depth=1.0)], None, T0, P)
    assert a is not None and b is not None
    assert a.fair == b.fair == pytest.approx(0.42)
    assert a.u == b.u


def test_lower_u_quote_weighs_more() -> None:
    ids = [ident(POLY, MatchClass.SAME), ident(HBAR, MatchClass.ADJUSTABLE)]
    f = fair_price(M, ids, [quote(POLY, 0.40, model_u=0.01), quote(HBAR, 0.50, model_u=0.04)], None, T0, P)
    assert f is not None and 0.40 < f.fair < 0.45
    assert set(f.sources) == {POLY, HBAR}


# --- R60, R87: only usable references; one source is wider -------------------------------------


def test_rejected_reference_adds_nothing() -> None:
    ids = [ident(DERIBIT, MatchClass.ADJUSTABLE), ident(DIP, MatchClass.DIFFERENT, why="clause")]
    f = fair_price(M, ids, [quote(DERIBIT, 0.20), quote(DIP, 0.90)], None, T0, P)
    assert f is not None and f.fair == pytest.approx(0.20) and f.sources == (DERIBIT,)


def test_no_usable_quote_gives_none() -> None:
    assert fair_price(M, [ident(DIP, MatchClass.DIFFERENT)], [quote(DIP, 0.9)], None, T0, P) is None
    assert fair_price(M, [ident(DERIBIT, MatchClass.SAME)], [], None, T0, P) is None
    # a result for another market never prices this one
    other = [ident(DERIBIT, MatchClass.SAME, market=MarketId("m-other"))]
    assert fair_price(M, other, [quote(DERIBIT, 0.3)], None, T0, P) is None
    assert fair_price(M, [ident(None, MatchClass.DIFFERENT)], [quote(DERIBIT, 0.3)], None, T0, P) is None


def test_fed_one_source_wider_u() -> None:
    """R87: Fed has one source (Polymarket CLOB, model_u = half spread): u is wider, and the record says src1."""
    half_spread = 0.02
    one = fair_price(M, [ident(POLY, MatchClass.SAME)], [quote(POLY, 0.50, model_u=half_spread)], None, T0, P)
    two = fair_price(M, [ident(POLY, MatchClass.SAME), ident(POLY2, MatchClass.SAME)],
                     [quote(POLY, 0.50, model_u=half_spread), quote(POLY2, 0.50, model_u=half_spread)], None, T0, P)
    assert one is not None and two is not None
    assert one.u >= half_spread + ONE_SOURCE_U  # still >= half the CLOB spread (R87)
    assert one.u > two.u
    assert record_extras([ident(POLY, MatchClass.SAME)], one).get("src1") is True
    assert "src1" not in record_extras([], two)


def test_disagreement_widens_u() -> None:
    ids = [ident(POLY, MatchClass.SAME), ident(POLY2, MatchClass.SAME)]
    near = fair_price(M, ids, [quote(POLY, 0.50), quote(POLY2, 0.51)], None, T0, P)
    far = fair_price(M, ids, [quote(POLY, 0.40), quote(POLY2, 0.60)], None, T0, P)
    assert near is not None and far is not None
    assert far.u >= 0.10 and far.u > near.u


def test_sigma_f_tracks_moves() -> None:
    ids = [ident(DERIBIT, MatchClass.SAME)]
    f1 = fair_price(M, ids, [quote(DERIBIT, 0.40)], None, T0, P)
    assert f1 is not None and f1.sigma_f == SIGMA_F_FLOOR
    still = fair_price(M, ids, [quote(DERIBIT, 0.40)], f1, T0 + timedelta(seconds=10), P)
    jump = fair_price(M, ids, [quote(DERIBIT, 0.60)], f1, T0 + timedelta(seconds=10), P)
    assert still is not None and jump is not None
    assert still.sigma_f == SIGMA_F_FLOOR
    assert jump.sigma_f > 5 * SIGMA_F_FLOOR


money_prob = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)


@given(
    st.lists(st.tuples(money_prob, st.floats(0.0, 1e6), st.floats(0.0, 7200.0),
                       st.one_of(st.none(), st.floats(0.0, 0.5))), min_size=1, max_size=4),
)
def test_fair_price_bounds_property(rows: list[tuple[float, float, float, float | None]]) -> None:
    """Money property: F lies between the lowest and highest usable quote; u is in [0, 1] and at least the
    spread of the quotes around F; depth never changes F."""
    keys = [RefKey("polymarket", f"m{i}", None) for i in range(len(rows))]
    ids = [ident(k, MatchClass.SAME) for k in keys]
    qs = [quote(k, prob, depth, age, mu) for k, (prob, depth, age, mu) in zip(keys, rows, strict=True)]
    f = fair_price(M, ids, qs, None, T0, P)
    assert f is not None
    probs = [r[0] for r in rows]
    assert min(probs) - 1e-12 <= f.fair <= max(probs) + 1e-12
    assert 0.0 <= f.u <= 1.0
    assert f.u >= min(1.0, max(abs(p - f.fair) for p in probs)) - 1e-12
    flat = fair_price(M, ids, [quote(k, prob, 0.0, age, mu) for k, (prob, _, age, mu) in zip(keys, rows, strict=True)],
                      None, T0, P)
    assert flat is not None and flat.fair == f.fair and flat.u == f.u


# --- PriceBook: owner of the F history ----------------------------------------------------------


def _f(t: datetime, fair: float) -> FairPrice:
    return FairPrice(M, Prob(fair), Prob(0.02), 0.001, (DERIBIT,), t)


def test_price_book_history() -> None:
    b = PriceBook()
    assert b.latest(M) is None and b.since(M) is None and b.at(M, T0) is None
    for i, fair in enumerate((0.30, 0.35, 0.41)):
        b.update(_f(T0 + timedelta(seconds=10 * i), fair))
    assert b.latest(M) is not None and b.latest(M).fair == 0.41  # type: ignore[union-attr]
    assert b.since(M) == T0
    assert b.at(M, T0 - timedelta(seconds=1)) is None  # before the history: unknown, never invented
    assert b.at(M, T0).fair == 0.30  # type: ignore[union-attr]
    assert b.at(M, T0 + timedelta(seconds=9)).fair == 0.30  # type: ignore[union-attr]
    assert b.at(M, T0 + timedelta(seconds=10)).fair == 0.35  # type: ignore[union-attr]
    assert b.at(M, T0 + timedelta(hours=5)).fair == 0.41  # type: ignore[union-attr]
    assert b.at(MarketId("other"), T0) is None


def test_price_book_clock_step_back() -> None:
    """A wall-clock step back drops the F values after the new time; no crash."""
    b = PriceBook()
    b.update(_f(T0, 0.30))
    b.update(_f(T0 + timedelta(seconds=20), 0.50))
    b.update(_f(T0 + timedelta(seconds=10), 0.40))
    assert b.latest(M).fair == 0.40  # type: ignore[union-attr]
    assert b.at(M, T0 + timedelta(seconds=30)).fair == 0.40  # type: ignore[union-attr]
    b.update(_f(T0 + timedelta(seconds=10), 0.45))  # same time: replaced
    assert [b.at(M, T0).fair, b.latest(M).fair] == [0.30, 0.45]  # type: ignore[union-attr]


def test_price_book_bounded() -> None:
    b = PriceBook(max_len=3)
    for i in range(5):
        b.update(_f(T0 + timedelta(seconds=i), 0.1 * (i + 1)))
    assert b.since(M) == T0 + timedelta(seconds=2)
    assert b.at(M, T0) is None


def test_make_pricer_and_no_stub() -> None:
    assert isinstance(pricer.make_pricer(P), PriceBook)
    assert not hasattr(pricer, "STUB")


# --- R118: record refs only through feeds.keys.record_ref ---------------------------------------


def test_record_extras_used_and_rejected() -> None:
    """R130: `ref` = used references, `rj` = Rejected ones, each only as record_ref; `rh` split the same way."""
    ids = [ident(DIP, MatchClass.DIFFERENT, why="clause", vh="a" * 64, rh="b" * 64),
           ident(DERIBIT, MatchClass.ADJUSTABLE, vh="a" * 64, rh="c" * 64)]
    f = FairPrice(M, Prob(0.2), Prob(0.03), 0.001, (DERIBIT,), T0)
    ex = record_extras(ids, f)
    assert ex == {"ref": [record_ref(DERIBIT)], "rj": [record_ref(DIP)], "rn": 2,
                  "rh": ["a" * 8, "c" * 8, "b" * 8], "src1": True}
    assert all(key_text(k) not in json.dumps(ex) for k in (DIP, DERIBIT))  # never the full dated key
    assert record_extras([ident(None, MatchClass.DIFFERENT)], None) == {}
    # a usable reference with no quote is neither used nor rejected; a Price model ref has no text hash
    unquoted = ident(POLY, MatchClass.SAME, vh="a" * 64, rh="d" * 64)
    pm = FairPrice(M, Prob(0.4), Prob(0.03), 0.001, (HBAR,), T0)
    ex2 = record_extras([unquoted, ident(HBAR, MatchClass.ADJUSTABLE, vh="a" * 64)], pm)
    assert ex2 == {"ref": [record_ref(HBAR)], "rn": 1, "rh": ["a" * 8, None], "src1": True}
    two = FairPrice(M, Prob(0.4), Prob(0.03), 0.001, (POLY, HBAR), T0)
    assert "src1" not in record_extras([unquoted, ident(HBAR, MatchClass.ADJUSTABLE)], two)


def test_record_ref_cap_and_count() -> None:
    """R130: 4 refs -> 3 kept, used first, then rejected; rn = 4."""
    rj1 = RefKey("polymarket", "rejected-one", None)
    rj2 = RefKey("polymarket", "rejected-two", None)
    ids = [ident(rj1, MatchClass.DIFFERENT, rh="1" * 64), ident(rj2, MatchClass.DIFFERENT, rh="2" * 64),
           ident(POLY, MatchClass.SAME, rh="3" * 64), ident(POLY2, MatchClass.SAME, rh="4" * 64)]
    f = FairPrice(M, Prob(0.4), Prob(0.03), 0.001, (POLY, POLY2), T0)
    ex = record_extras(ids, f)
    assert ex["ref"] == [record_ref(POLY), record_ref(POLY2)]
    assert ex["rj"] == [record_ref(rj1)]
    assert ex["rn"] == 4
    assert ex["rh"] == [None, "3" * 8, "4" * 8, "1" * 8]  # no venue hash in these results
    four = FairPrice(M, Prob(0.4), Prob(0.03), 0.001, (POLY, POLY2, rj1, rj2), T0)  # 4 used: 3 kept, no rj
    ids4 = [ident(k, MatchClass.SAME) for k in (POLY, POLY2, rj1, rj2)]
    ex4 = record_extras(ids4, four)
    assert ex4["ref"] == [record_ref(k) for k in (POLY, POLY2, rj1)] and "rj" not in ex4 and ex4["rn"] == 4


def test_record_size_worst_case_refs() -> None:
    """R130, R6: cap reached with the longest dated keys, rh and src1 present: the record stays < 1024 B."""
    keys = [dated_key(RefKey("deribit", f"BTC-18DEC26-{600000 + i}-C", str(600000 + i)), TARGET) for i in range(2)]
    keys += [dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", "0.0123456789"), TARGET), DIP]
    ids = [ident(k, MatchClass.ADJUSTABLE, vh="d" * 64, rh=f"{i}" * 64) for i, k in enumerate(keys[:1])]
    ids += [ident(k, MatchClass.DIFFERENT, why="w" * 200, vh="d" * 64, rh=f"{i + 5}" * 64) for i, k in enumerate(keys[1:])]
    f = FairPrice(M, Prob(0.2), Prob(0.03), 0.001, (keys[0],), T0)
    ex = record_extras(ids, f)
    assert ex["rn"] == 4 and len(ex["ref"]) + len(ex["rj"]) == 3 and ex["src1"] is True  # type: ignore[arg-type]
    for kind in DecisionKind:
        sp = StalenessProof(T0, "first_seen", timedelta(days=30), Prob(0.987654), Prob(0.123456), Micros(987_654),
                            "unknown_seen_before_start", Usd(123456.78))
        take = TakeOrder(IntentId("01a21f39-d771-70ef-944d-5abc2cf85d99"), "BUY_NO", Micros(987_654),
                         Usd(1.0), sp)
        d = Decision(M, kind, "c" * 60, "x" * 200, "y" * 300, MatchClass.ADJUSTABLE, Prob(0.123456),
                     Prob(0.0345678), Prob(0.0456789), QuotePair(Micros(123_456), Micros(987_654), Usd(1.0)),
                     take, reprice_id=IntentId("01a21f39-d771-70ef-944d-5abc2cf85d99"), reprice_phase="cancel")
        raw = encode(d, "f" * 64, "uaid:paper:x", {"t": T0, "ri": "01a21f39", "rv": {"v": "proceed", "c": "z" * 60},
                                                  **ex})
        assert len(raw) < 1024, len(raw)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -0.01, 1.01])
def test_bad_quote_adds_nothing(bad: float) -> None:
    """A non-finite or out-of-range price, or a non-finite model_u, makes that quote unusable; it never gives
    F = 0 with u = 0 and never hides the other quotes."""
    ids = [ident(DERIBIT, MatchClass.SAME), ident(HBAR, MatchClass.ADJUSTABLE)]
    assert fair_price(M, ids[:1], [quote(DERIBIT, bad)], None, T0, P) is None
    f = fair_price(M, ids, [quote(DERIBIT, bad), quote(HBAR, 0.60, model_u=0.03)], None, T0, P)
    assert f is not None and f.fair == pytest.approx(0.60) and f.sources == (HBAR,)
    if not math.isfinite(bad) or bad < 0:
        g = fair_price(M, ids, [quote(DERIBIT, 0.40), quote(HBAR, 0.60, model_u=bad)], None, T0, P)
        assert g is not None and g.sources == (DERIBIT,) and g.fair == pytest.approx(0.40)


def test_sigma_f_decays_with_elapsed_time() -> None:
    """R54-style EWMA over elapsed time: the same past jump weighs less after a long quiet gap."""
    ids = [ident(DERIBIT, MatchClass.SAME)]
    f1 = fair_price(M, ids, [quote(DERIBIT, 0.40)], None, T0, P)
    jump = fair_price(M, ids, [quote(DERIBIT, 0.60)], f1, T0 + timedelta(seconds=10), P)
    assert jump is not None
    soon = fair_price(M, ids, [quote(DERIBIT, 0.60)], jump, T0 + timedelta(seconds=20), P)
    later = fair_price(M, ids, [quote(DERIBIT, 0.60)], jump, T0 + timedelta(hours=12), P)
    assert soon is not None and later is not None
    assert later.sigma_f < soon.sigma_f < jump.sigma_f + 1e-12
    assert later.sigma_f == SIGMA_F_FLOOR  # twelve half-lives later the jump is forgotten


def test_price_book_same_time_replaces() -> None:
    """One entry per time: a same-time update replaces, so it never evicts older history."""
    b = PriceBook(max_len=2)
    b.update(_f(T0, 0.30))
    b.update(_f(T0 + timedelta(seconds=10), 0.40))
    b.update(_f(T0 + timedelta(seconds=10), 0.45))
    assert b.since(M) == T0 and b.latest(M).fair == 0.45  # type: ignore[union-attr]


def test_u_at_age_nan_is_full_uncertainty() -> None:
    f = FairPrice(M, Prob(0.4), Prob(math.nan), 0.001, (HBAR,), T0)
    assert u_at_age(f, 60.0, P) == 1.0


def test_pricer_non_finite_gives_no_f() -> None:
    """Controller ruling on item 1: any non-finite input adds nothing and is never clipped to 0; with no finite
    source there is no F (decide() then Refuses `no_usable_reference`)."""
    ids = [ident(DERIBIT, MatchClass.SAME), ident(HBAR, MatchClass.ADJUSTABLE)]
    for bad in (math.nan, math.inf, -math.inf):
        assert fair_price(M, ids, [quote(DERIBIT, bad), quote(HBAR, 0.5, model_u=bad)], None, T0, P) is None
        f = fair_price(M, ids, [quote(DERIBIT, 0.3), quote(HBAR, 0.5, model_u=bad)], None, T0, P)
        assert f is not None and all(map(math.isfinite, (f.fair, f.u, f.sigma_f))) and f.sources == (DERIBIT,)
    nan_prev = FairPrice(M, Prob(0.4), Prob(0.02), math.nan, (DERIBIT,), T0 - timedelta(seconds=10))
    g = fair_price(M, ids[:1], [quote(DERIBIT, 0.3)], nan_prev, T0, P)
    assert g is not None and math.isfinite(g.sigma_f) and math.isfinite(g.u)


def test_pricer_uses_policy_constants() -> None:
    """R133: the pricer reads every constant from the Policy (distinct values here); the module keeps none."""
    p = dataclasses.replace(P, sigma_f_floor=0.06, u_age_rate_min=0.12, sigma_f_half_life_s=60.0,
                            adjustable_basis_u=Prob(0.03), one_source_u=Prob(0.07), u_weight_floor=0.2)
    one = fair_price(M, [ident(DERIBIT, MatchClass.ADJUSTABLE)], [quote(DERIBIT, 0.4, age_s=900.0)], None, T0, p)
    assert one is not None
    assert one.u == pytest.approx(0.03 + 0.12 / 60.0 * 30.0 + 0.07)  # basis + age rate x sqrt(900 s) + one source
    assert one.sigma_f == pytest.approx(0.06 / 60.0)  # sigma_F starts at its floor
    later = fair_price(M, [ident(DERIBIT, MatchClass.ADJUSTABLE)], [quote(DERIBIT, 0.6)], one,
                       T0 + timedelta(seconds=10), p)
    assert later is not None and later.sigma_f > 0.06 / 60.0
    decayed = fair_price(M, [ident(DERIBIT, MatchClass.ADJUSTABLE)], [quote(DERIBIT, 0.6)], later,
                         T0 + timedelta(seconds=610), p)
    assert decayed is not None and decayed.sigma_f == pytest.approx(0.06 / 60.0)  # 10 half-lives of 60 s
    # the weight floor: two zero-u quotes weigh the same, both at the floor
    ids = [ident(POLY, MatchClass.SAME), ident(POLY2, MatchClass.SAME)]
    two = fair_price(M, ids, [quote(POLY, 0.4), quote(POLY2, 0.5)], None, T0, p)
    assert two is not None and two.fair == pytest.approx(0.45)
    assert two.u == pytest.approx(0.2 / math.sqrt(2) + 0.05)  # combined at the floor + disagreement
    f = FairPrice(M, Prob(0.4), Prob(0.03), 0.0, (HBAR,), T0)
    assert u_at_age(f, 3600.0, p) == pytest.approx(0.03 + 0.12)  # the age rate is per sqrt(hour)
    assert not any(hasattr(pricer, n) for n in ("SIGMA_F_FLOOR", "SIGMA_F_HALF_LIFE_S", "ADJUSTABLE_BASIS_U",
                                                 "ONE_SOURCE_U", "U_WEIGHT_FLOOR"))
    assert pricer.HISTORY_MAX == 20_000


@pytest.mark.parametrize("wf", [1e-200, 1e-160, 1e-155])
def test_tiny_weight_floor_two_sources(wf: float) -> None:
    """M3a: a weight floor so small that 1/u^2 overflows gives no F (None), never an exception and never a NaN
    clipped into a bound (F 1.0)."""
    p = dataclasses.replace(P, u_weight_floor=wf, u_age_rate_min=1e-300, sigma_f_floor=1e-300)
    ids = [ident(DERIBIT, MatchClass.SAME), ident(POLY, MatchClass.SAME)]
    f = fair_price(M, ids, [quote(DERIBIT, 0.30), quote(POLY, 0.32)], None, T0, p)
    assert f is None


def test_fair_price_never_clips_nan(monkeypatch: pytest.MonkeyPatch) -> None:
    """M3a: any non-finite intermediate (weights, their sum, F, u, sigma_F) gives None, never a clipped bound."""
    ids = [ident(DERIBIT, MatchClass.SAME), ident(POLY, MatchClass.SAME)]
    qs = [quote(DERIBIT, 0.30), quote(POLY, 0.32)]
    assert fair_price(M, ids, qs, None, T0, P) is not None
    nan_rate = dataclasses.replace(P, u_age_rate_min=math.inf)
    assert fair_price(M, ids, [quote(DERIBIT, 0.30, age_s=60.0), quote(POLY, 0.32, age_s=60.0)], None, T0,
                      nan_rate) is None  # an infinite age term is a non-finite intermediate: no F
    jump = FairPrice(M, Prob(0.3), Prob(0.02), 1e200, (DERIBIT,), T0 - timedelta(seconds=1))
    out = fair_price(M, ids[:1], [quote(DERIBIT, 0.30)], jump, T0, P)  # sigma_F^2 overflows
    assert out is None or all(map(math.isfinite, (out.fair, out.u, out.sigma_f)))
    monkeypatch.setattr(pricer, "_sigma_f", lambda *a: math.nan)
    assert fair_price(M, ids, qs, None, T0, P) is None


def test_tiny_weight_floor_single_source_no_f() -> None:
    """M3a rule: a non-finite weight is a non-finite intermediate, also with one source: no F."""
    p = dataclasses.replace(P, u_weight_floor=1e-160, u_age_rate_min=1e-300, sigma_f_floor=1e-300)
    assert fair_price(M, [ident(DERIBIT, MatchClass.SAME)], [quote(DERIBIT, 0.30)], None, T0, p) is None
    assert fair_price(M, [ident(DERIBIT, MatchClass.SAME)], [quote(DERIBIT, 0.30)], None, T0, P) is not None


R133_RANGES = {  # spec 7.10, inside each rule
    "sigma_f_floor": st.floats(1e-6, 0.999999), "u_age_rate_min": st.floats(0.0, 0.999999),
    "sigma_f_half_life_s": st.floats(1.0, 86400.0), "adjustable_basis_u": st.floats(0.0, 0.499999),
    "one_source_u": st.floats(0.0, 0.499999), "u_weight_floor": st.floats(1e-6, 0.5),
}


@given(
    pol=st.fixed_dictionaries(R133_RANGES),
    rows=st.lists(st.tuples(st.floats(0.0, 1.0), st.floats(0.0, 1e6), st.one_of(st.none(), st.floats(0.0, 0.5))),
                  min_size=1, max_size=3),
    prev_sigma=st.one_of(st.none(), st.floats(0.0, 1.0)), dt=st.floats(0.0, 86400.0),
)
def test_pricer_finite_over_policy_range(
    pol: dict[str, float], rows: list[tuple[float, float, float | None]], prev_sigma: float | None, dt: float
) -> None:
    """M3: over every R133 field inside its rule, fair_price gives a finite F (F, u, sigma_F in range) or None,
    never an exception; u_at_age stays in [0, 1]."""
    from mercatrix.policy import POLICY_RULES

    for k, v in pol.items():
        assert POLICY_RULES[k].holds(v), (k, v)
    p = dataclasses.replace(P, **pol)
    keys = [RefKey("polymarket", f"m{i}", None) for i in range(len(rows))]
    ids = [ident(k, MatchClass.ADJUSTABLE) for k in keys]
    qs = [quote(k, prob, 0.0, age, mu) for k, (prob, age, mu) in zip(keys, rows, strict=True)]
    prev = None if prev_sigma is None else FairPrice(M, Prob(0.5), Prob(0.02), prev_sigma, tuple(keys),
                                                     T0 - timedelta(seconds=dt))
    f = fair_price(M, ids, qs, prev, T0, p)
    if f is not None:
        assert 0.0 <= f.fair <= 1.0 and 0.0 <= f.u <= 1.0
        assert math.isfinite(f.sigma_f) and f.sigma_f >= 0.0
        assert 0.0 <= u_at_age(f, dt, p) <= 1.0


# --- gate-09 Sonnet test gaps ----------------------------------------------------------------


def test_sigma_f_divides_by_elapsed_time() -> None:
    """sigma_F^2 = lam x prev^2 + (1 - lam) x dF^2 / dt with dt = 30 s (not 1 s)."""
    ids = [ident(DERIBIT, MatchClass.SAME)]
    prev = FairPrice(M, Prob(0.40), Prob(0.02), SIGMA_F_FLOOR, (DERIBIT,), T0 - timedelta(seconds=30))
    f = fair_price(M, ids, [quote(DERIBIT, 0.46)], prev, T0, P)
    lam = 0.5 ** (30.0 / P.sigma_f_half_life_s)
    want = math.sqrt(lam * SIGMA_F_FLOOR**2 + (1 - lam) * 0.06**2 / 30.0)
    assert f is not None and f.sigma_f == pytest.approx(want, rel=1e-12)


def test_one_source_and_basis_terms_each_matter() -> None:
    """R87, R133: a single quote with model_u 0.03 gives u = model_u + one_source_u exactly (SAME); a listed
    ADJUSTABLE reference adds adjustable_basis_u on top."""
    p = dataclasses.replace(P, one_source_u=Prob(0.07), adjustable_basis_u=Prob(0.03))
    same = fair_price(M, [ident(POLY, MatchClass.SAME)], [quote(POLY, 0.5, model_u=0.03)], None, T0, p)
    adj = fair_price(M, [ident(POLY, MatchClass.ADJUSTABLE)], [quote(POLY, 0.5, model_u=0.03)], None, T0, p)
    assert same is not None and same.u == pytest.approx(0.03 + 0.07)
    assert adj is not None and adj.u == pytest.approx(0.03 + 0.03 + 0.07)


def test_age_term_uses_previous_sigma() -> None:
    """The quote's age term uses the previous F's sigma_F when it is above the floor: 0.01 x sqrt(100 s) = 0.1."""
    prev = FairPrice(M, Prob(0.5), Prob(0.02), 0.01, (POLY,), T0 - timedelta(seconds=10))
    f = fair_price(M, [ident(POLY, MatchClass.SAME)], [quote(POLY, 0.5, age_s=100.0)], prev, T0, P)
    assert f is not None and f.u == pytest.approx(0.1 + ONE_SOURCE_U)


def test_duplicate_quote_keys_counted_once() -> None:
    ids = [ident(POLY, MatchClass.SAME)]
    f = fair_price(M, ids, [quote(POLY, 0.40), quote(POLY, 0.90)], None, T0, P)
    assert f is not None and f.sources == (POLY,) and f.fair == 0.40


# --- R135: Fed outcome mapping ------------------------------------------------------------------


def test_fed_outcome_mapping() -> None:
    """R135: ONE function maps the Fed sources (each a P(no change): Polymarket "no change" YES mid, Kalshi H0) to
    the Prism YES price for either YES label; both sources give the same yes_prob."""
    from mercatrix.feeds.polymarket import FED_SLUG
    from mercatrix.pricer import fed_yes_prob

    poly = quote(RefKey("polymarket", FED_SLUG, None), 0.97)
    kalshi = quote(RefKey("kalshi", "KXFEDDECISION-26DEC-H0", None), 0.97)
    for refs in ([poly], [kalshi], [poly, kalshi]):
        assert fed_yes_prob("NO_CHANGE", refs) == pytest.approx(0.97)
        assert fed_yes_prob("CHANGE", refs) == pytest.approx(0.03)
    assert fed_yes_prob("CHANGE", [poly, dataclasses.replace(kalshi, yes_prob=Prob(0.95))]) == pytest.approx(0.04)
    assert fed_yes_prob("NO_CHANGE", []) is None
    assert fed_yes_prob("NO_CHANGE", [dataclasses.replace(poly, yes_prob=Prob(math.nan))]) is None
    assert fed_yes_prob("CHANGE", [dataclasses.replace(poly, yes_prob=Prob(math.nan)), kalshi]) == pytest.approx(0.03)
