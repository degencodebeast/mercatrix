"""Q-06e-2: `book_unavailable` is a stale input for the RiskGate. One Pull at entry (it cancels the market's live
orders, the R134 exit path), a stale episode (R31), and resume after stale_resume_ticks good ticks (R30)."""

from __future__ import annotations

from pathlib import Path

from test_risk_gate import BTC, NOW, FakeFeeds, check, gate, own, quote, view

from mercatrix.domain import Decision, DecisionKind, OrderState, Usd
from mercatrix.risk import BOOK_UNAVAILABLE, STALE_PULL, STALE_RESUME, STILL_STALE


def unavailable(m: str) -> Decision:
    return Decision(m, DecisionKind.HOLD, BOOK_UNAVAILABLE, "book read failed", None, None, None, None, None, None,
                    None)


def kc(ds: list[Decision], m: str = BTC) -> list[tuple[str, str]]:
    return [(d.kind.value, d.code) for d in ds if d.market == m]


def test_book_unavailable_pulls_once_then_resumes_after_three_good_ticks(tmp_path: Path) -> None:
    g = gate(tmp_path)
    live = view(orders=[own("i-1", BTC)])
    # entry: the gate's one Pull replaces the Hold, and one stale episode is written
    assert kc(check(g, [unavailable(BTC)], live)) == [("pull", STALE_PULL)]
    assert BTC in g.stale_markets()
    eps = list(g.store.events("stale_episode"))
    assert len(eps) == 1 and "book unavailable" in str(eps[0].data["refs"])
    # still bad and the Pull's cancel has not taken: Pull again, no new episode
    assert kc(check(g, [unavailable(BTC)], live)) == [("pull", STALE_PULL)]
    assert len(list(g.store.events("stale_episode"))) == 1
    # still bad and no own order is left: Hold still_stale
    assert kc(check(g, [unavailable(BTC)], view())) == [("hold", STILL_STALE)]
    # good ticks: two waits, the third good tick resumes (stale_resume_ticks = 3)
    for _ in range(2):
        assert kc(check(g, [quote(BTC)], view(), refs={BTC: []})) == [("hold", STALE_RESUME)]
    assert kc(check(g, [quote(BTC)], view(), refs={BTC: []})) == [("quote", "quote")]
    assert BTC not in g.stale_markets()


def test_bad_book_restarts_the_resume_count(tmp_path: Path) -> None:
    g = gate(tmp_path)
    check(g, [unavailable(BTC)], view())
    check(g, [quote(BTC)], view(), refs={BTC: []})
    check(g, [unavailable(BTC)], view())  # a bad tick in the middle: the good count starts again
    assert kc(check(g, [quote(BTC)], view(), refs={BTC: []})) == [("hold", STALE_RESUME)]
    assert kc(check(g, [quote(BTC)], view(), refs={BTC: []})) == [("hold", STALE_RESUME)]
    assert kc(check(g, [quote(BTC)], view(), refs={BTC: []})) == [("quote", "quote")]


def test_other_markets_keep_quoting_while_one_book_is_unavailable(tmp_path: Path) -> None:
    g = gate(tmp_path)
    other = "m-other"
    out = check(g, [unavailable(BTC), quote(other)], view(), refs={other: []})
    assert kc(out, BTC) == [("pull", STALE_PULL)] and kc(out, other) == [("quote", "quote")]


def test_three_bad_episodes_in_an_hour_trip_like_any_stale(tmp_path: Path) -> None:
    """R31: the episode counter is the shared one (stale_pulls_per_hour_trip)."""
    from datetime import timedelta

    g = gate(tmp_path)
    for i in range(3):
        t = NOW + timedelta(minutes=10 * i)
        check(g, [unavailable(BTC)], view(), now=t)
        for _ in range(3):  # good ticks end the episode
            check(g, [quote(BTC)], view(), now=t, refs={BTC: []})
    assert any(e.data.get("trip") for e in g.store.events("stale_episode"))


def test_unused_helpers_stay_imported() -> None:
    assert FakeFeeds and Usd and OrderState  # keep the shared helper imports honest
