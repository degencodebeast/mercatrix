"""Ticket 20: widen before scheduled events. A hashed Policy list; inside an event's window decide() widens the
named markets' quotes. One way only: never narrower, never a side that would not place anyway."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import LIVE_POLICY, PAPER_POLICY
from hypothesis import given
from hypothesis import strategies as st
from test_records import EXTRAS, HASH, UAID, _worst_decision
from test_strategy import NOW, STRAT, P, border, fair, kinds, own, record, view

from mercatrix.domain import Decision, DecisionKind, Prob
from mercatrix.policy import EVENT_NAME_MAX, ScheduledEvent, load_policy, policy_hash
from mercatrix.records import MAX_RECORD_BYTES, encode

FED_ID = "01a1f016-9f98-720a-9e81-6c21eed12758"
OTHER_ID = "01a1f01b-f10b-7416-a1e8-70a2248e1880"
AT = NOW + timedelta(hours=1)
BEFORE = timedelta(minutes=30)
AFTER = timedelta(minutes=15)
WIDEN = Prob(0.03)  # u 0.5c + 3c = 3.5c: above delta_min (2c), so delta is 3.5c (R67: event_add is inside the max)


def event(name: str = "ev one", markets: tuple[str, ...] = ("m-btc",), widen: Prob = WIDEN) -> ScheduledEvent:
    return ScheduledEvent(name, AT, markets, BEFORE, AFTER, widen)


def with_events(*events: ScheduledEvent):  # type: ignore[no-untyped-def]
    return dataclasses.replace(P, scheduled_events=tuple(events))


def decide_at(now: datetime, p=P, f: float = 0.40, **kw):  # type: ignore[no-untyped-def]
    v = dataclasses.replace(view(fair(f, at=now), **kw), now=now)
    return STRAT.decide(v, p)


def quote_of(ds: list[Decision]) -> Decision:
    return next(d for d in ds if d.quote is not None)


# --- window edges -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "active"),
    [
        (AT - BEFORE - timedelta(seconds=1), False),  # just before the start
        (AT - BEFORE, True),  # at the start
        (AT, True),
        (AT + AFTER, True),  # at the end
        (AT + AFTER + timedelta(seconds=1), False),  # just after the end
    ],
)
def test_window_edges(now: datetime, active: bool) -> None:
    out = decide_at(now, with_events(event()))
    d = quote_of(out)
    assert d.quote is not None
    if active:
        assert (d.quote.bid, d.quote.ask) == (360_000, 440_000)
        assert d.delta == pytest.approx(0.035) and d.event == "ev one"
    else:
        assert (d.quote.bid, d.quote.ask) == (380_000, 420_000)
        assert d.delta == pytest.approx(0.02) and d.event is None


# --- widen only -------------------------------------------------------------------------------------------


@given(f=st.floats(0.03, 0.97), widen=st.floats(0.001, 0.10))
def test_widen_never_narrows_or_adds_a_side(f: float, widen: float) -> None:
    base = decide_at(AT, P, f)
    wide = decide_at(AT, with_events(event(widen=Prob(widen))), f)
    assert [(d.kind, d.code) for d in base] == [(d.kind, d.code) for d in wide]
    for b, w in zip(base, wide, strict=True):
        if b.quote is None:
            assert w.quote is None
            continue
        assert w.quote is not None
        assert w.quote.bid is None or (b.quote.bid is not None and w.quote.bid <= b.quote.bid)
        assert w.quote.ask is None or (b.quote.ask is not None and w.quote.ask >= b.quote.ask)
        assert w.delta is not None and b.delta is not None and w.delta >= b.delta


def test_widen_never_places_a_side_the_base_quote_would_not() -> None:
    """A resting foreign ask at 38c makes the base bid (38c) cross. The wider bid (35c) would not cross; it must
    still not be placed."""
    foreign = [(border("i-seed", "BUY_NO", 38), AT - timedelta(minutes=30))]
    base = decide_at(AT, P, foreign=foreign)
    wide = decide_at(AT, with_events(event()), foreign=foreign)
    assert quote_of(base).quote.bid is None  # type: ignore[union-attr]
    assert quote_of(wide).quote.bid is None  # type: ignore[union-attr]
    assert quote_of(wide).quote.ask == 440_000  # type: ignore[union-attr]


def test_event_forces_a_reprice_outward_not_inward() -> None:
    resting = [own("i-bid", "BUY_YES", 38, 0.40), own("i-ask", "BUY_NO", 42, 0.40)]  # at the base quote: it rests
    assert kinds(decide_at(AT, P, own_orders=resting)) == [(DecisionKind.HOLD, "resting")]
    out = decide_at(AT, with_events(event()), own_orders=resting)
    assert [(d.kind, d.reprice_phase) for d in out] == [(DecisionKind.REPRICE, "cancel")]
    assert out[0].event == "ev one"
    # an order already wider than the new price is never pulled in: it rests, as it does without the event
    wide = own("i-wide", "BUY_YES", 30, 0.40)
    assert kinds(decide_at(AT, P, own_orders=[wide])) == kinds(decide_at(AT, with_events(event()), own_orders=[wide]))


def test_event_never_starts_or_changes_a_take() -> None:
    base = [d for d in decide_at(AT, P) if d.kind == DecisionKind.TAKE]
    wide = [d for d in decide_at(AT, with_events(event())) if d.kind == DecisionKind.TAKE]
    assert base == wide


# --- unaffected markets -----------------------------------------------------------------------------------


def test_unaffected_market_is_unchanged() -> None:
    p = with_events(event(markets=(OTHER_ID,)))
    assert decide_at(AT, p) == decide_at(AT, P)
    assert all(d.event is None for d in decide_at(AT, p))


# --- the record -------------------------------------------------------------------------------------------


def test_decision_record_names_the_event() -> None:
    d = quote_of(decide_at(AT, with_events(event())))
    r = record(d)
    assert r["ev"] == "ev one"
    assert str(r["why"]).startswith('event "ev one" +3.0c; ')
    assert "ev" not in record(quote_of(decide_at(AT, P)))


def test_r6_worst_record_with_an_event_name_stays_under_1024() -> None:
    longest = "E" * EVENT_NAME_MAX
    for kind in DecisionKind:
        d = dataclasses.replace(_worst_decision(kind), event=longest)
        raw = encode(d, HASH, UAID, {**EXTRAS[kind]})
        assert len(raw) < MAX_RECORD_BYTES, (kind, len(raw))
        assert f'"ev":"{longest}"'.encode() in raw


# --- the Policy -------------------------------------------------------------------------------------------


def _toml(events: str) -> str:
    return PAPER_POLICY.read_text().replace(_events_line(PAPER_POLICY.read_text()), events)


def _events_line(text: str) -> str:
    return next(ln for ln in text.splitlines() if ln.startswith("scheduled_events"))


def _entry(**over: str) -> str:
    f = {"name": '"x"', "at": '"2026-12-09T19:00:00Z"', "markets": f'["{FED_ID}"]', "window_before_s": "3600",
         "window_after_s": "1800", "widen": "0.03"}
    f.update(over)
    return "{ " + ", ".join(f"{k} = {v}" for k, v in f.items()) + " }"


def _load(tmp_path: Path, entries: str):  # type: ignore[no-untyped-def]
    f = tmp_path / "p.toml"
    f.write_text(_toml(f"scheduled_events = [{entries}]"))
    return load_policy(str(f))


def test_a_valid_entry_loads(tmp_path: Path) -> None:
    p, _ = _load(tmp_path, _entry())
    assert p.scheduled_events == (ScheduledEvent("x", datetime(2026, 12, 9, 19, tzinfo=UTC), (FED_ID,),
                                                 timedelta(hours=1), timedelta(minutes=30), Prob(0.03)),)


@pytest.mark.parametrize(
    "over",
    [
        {"at": '"2026-12-09 19:00"'},  # no Z
        {"at": '"2026-13-09T19:00:00Z"'},  # not a date
        {"at": "5"},
        {"at": '"2026-12-09Z"'},  # partial ISO text
        {"at": '"2026-12-09T19Z"'},
        {"at": '"2026-12-09T19:00Z"'},  # no seconds
        {"at": '"2026-12-09T19:00:00+05:00Z"'},  # an offset is not UTC text
        {"window_before_s": "-1"},
        {"window_after_s": "-1"},
        {"window_before_s": "172801"},  # over 48 h
        {"window_after_s": "172801"},
        {"window_before_s": "1.5"},
        {"markets": '["btc-60k"]'},  # not a market id form
        {"markets": "[]"},
        {"markets": '["' + FED_ID + '", "' + FED_ID + '"]'},  # duplicate
        {"widen": "0"},
        {"widen": "-0.01"},
        {"widen": "0.11"},  # over the cap
        {"widen": "nan"},
        {"name": '""'},
        {"name": '"' + "n" * (EVENT_NAME_MAX + 1) + '"'},
        {"name": '"café"'},  # ASCII only
    ],
)
def test_a_bad_entry_fails_the_load(tmp_path: Path, over: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="scheduled_events"):
        _load(tmp_path, _entry(**over))


def test_an_unknown_key_or_a_non_list_fails_the_load(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="scheduled_events"):
        _load(tmp_path, _entry().replace("}", ', extra = 1 }'))
    f = tmp_path / "q.toml"
    f.write_text(_toml("scheduled_events = 3"))
    with pytest.raises(ValueError, match="scheduled_events"):
        load_policy(str(f))


def test_the_list_is_inside_the_policy_hash() -> None:
    text = PAPER_POLICY.read_text()
    line = _events_line(text)
    hashes = {
        policy_hash(text),
        policy_hash(text.replace(line, "scheduled_events = []")),
        policy_hash(text.replace(line, f"scheduled_events = [{_entry()}]")),
        policy_hash(text.replace(line, f"scheduled_events = [{_entry(widen='0.04')}]")),
    }
    assert len(hashes) == 4


def test_the_shipped_policies() -> None:
    paper, _ = load_policy(str(PAPER_POLICY))
    assert [e.name for e in paper.scheduled_events] == ["test event"]
    live, _ = load_policy(str(LIVE_POLICY))
    assert [e.name for e in live.scheduled_events] == ["Fed FOMC"]
    fomc = live.scheduled_events[0]
    assert fomc.at == datetime(2026, 12, 9, 19, tzinfo=UTC) and fomc.markets == (FED_ID,)
    # the PAPER test event never appears in the LIVE file
    assert "test event" not in LIVE_POLICY.read_text().lower().replace("fed fomc", "")
    assert all("test" not in e.name.lower() for e in live.scheduled_events)


def test_the_live_fomc_date_is_marked_inferred() -> None:
    text = LIVE_POLICY.read_text()
    i = text.index("\nscheduled_events = ")
    assert "[I: time not on the Fed page]" in text[max(0, i - 500) : i]


def test_widen_is_strictly_wider_than_the_base_quote() -> None:
    """Base delta 20c (u 20c); the event adds 3c on u: both sides move out by 3c. A narrowing change (a sign
    flip on the add) gives a bid above 30c or an ask below 70c and fails here."""
    base = quote_of(_with_u(P)).quote
    wide = quote_of(_with_u(with_events(event()))).quote
    assert base is not None and wide is not None
    assert (base.bid, base.ask) == (300_000, 700_000)
    assert (wide.bid, wide.ask) == (270_000, 730_000)


def _with_u(p):  # type: ignore[no-untyped-def]
    v = dataclasses.replace(view(fair(0.50, u=0.20, at=AT)), now=AT)
    return STRAT.decide(v, p)


def test_forced_reprice_is_cancel_only_then_a_wider_place_on_base_sides_only() -> None:
    """The outward force adds no order by itself: the cancel phase carries no quote and no take. The place phase
    that follows holds only sides the base quote has, each at or beyond the base price."""
    resting = [own("i-bid", "BUY_YES", 38, 0.40), own("i-ask", "BUY_NO", 42, 0.40)]
    cancel = decide_at(AT, with_events(event()), own_orders=resting)
    assert [(d.kind, d.reprice_phase, d.quote, d.take) for d in cancel] == [(DecisionKind.REPRICE, "cancel", None, None)]
    ready = {"own_orders": [], "repricing": "ready", "reprice_id": "i-bid"}
    base_q = quote_of(decide_at(AT, P, **ready)).quote
    wide_q = quote_of(decide_at(AT, with_events(event()), **ready)).quote
    assert base_q is not None and wide_q is not None
    assert (wide_q.bid, wide_q.ask) == (360_000, 440_000) and (base_q.bid, base_q.ask) == (380_000, 420_000)
    foreign = [(border("i-seed", "BUY_NO", 38), AT - timedelta(minutes=30))]
    crossed = quote_of(decide_at(AT, with_events(event()), foreign=foreign, **ready)).quote
    assert crossed is not None and crossed.bid is None  # a side the base quote would not place is not placed


def test_inside_a_window_the_size_equals_the_no_event_size() -> None:
    base = quote_of(decide_at(AT, P)).quote
    wide = quote_of(decide_at(AT, with_events(event()))).quote
    assert base is not None and wide is not None and wide.size == base.size == P.unit_usd


def test_overlapping_events_on_one_market_apply_the_widest() -> None:
    small, big = event("small", widen=Prob(0.03)), event("big", widen=Prob(0.06))
    for order in ((small, big), (big, small)):
        d = quote_of(decide_at(AT, with_events(*order)))
        assert d.event == "big" and d.delta == pytest.approx(0.065)
        assert d.quote is not None and (d.quote.bid, d.quote.ask) == (330_000, 470_000)


def test_the_live_fomc_window_has_margin_for_a_one_hour_time_error() -> None:
    live, _ = load_policy(str(LIVE_POLICY))
    fomc = live.scheduled_events[0]
    assert fomc.before >= timedelta(hours=3) and fomc.after >= timedelta(hours=2)


def test_the_live_fomc_comment_gives_the_date_and_time_sources() -> None:
    assert ("Dec 9 2026, date confirmed on the Fed calendar; 19:00 UTC from the market rules "
            "[I: time not on the Fed page]") in LIVE_POLICY.read_text()
