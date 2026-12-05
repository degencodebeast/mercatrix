"""Gate 04b F1, F2: a loss window is L(now) - L(window start), L = the R96 total (realized + open marked at F, fees
in). The session window starts at a rearm, the daily window at the first tick at or after 00:00 UTC; each start is a
Store event that carries L, so a restart rebuilds both."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from test_risk_gate import FakeFeeds, view

from mercatrix.domain import (
    FairPrice,
    LossView,
    MarketId,
    PreflightCheck,
    PreflightReport,
    Prob,
    TradingState,
    Usd,
)
from mercatrix.policy import load_policy
from mercatrix.pricer import PriceBook
from mercatrix.risk import RearmRefused, RiskGate
from mercatrix.store import SqliteStore, StoreEvent

M = MarketId("m-1")
P = load_policy(str(PAPER_POLICY))[0]
DAY1 = datetime(2026, 12, 5, 23, 50, tzinfo=UTC)
OK = PreflightReport(checks=(PreflightCheck("x", "PASS", ""),), ok=True)


def _gate(tmp_path: Path) -> RiskGate:
    return RiskGate(P, SqliteStore(str(tmp_path / "s.db")))


def _fill(g: RiskGate, fid: str, at: datetime, side: str, shares: int, price: int) -> None:
    g.store.append(StoreEvent("fill", at, {"fill_id": fid, "intent": "i-" + fid, "market": M, "side": side,
                                           "shares": shares, "price": price, "fee_usd": 0.0}))


def _book(fair: float, at: datetime) -> PriceBook:
    b = PriceBook()
    b.update(FairPrice(M, Prob(fair), Prob(0.02), 0.001, (), at))
    return b


def test_carried_position_loss_counts_after_rearm_and_midnight(tmp_path: Path) -> None:
    """The gate probe: 4 YES at 90c at 23:50 UTC, a rearm, F 0.10 at 00:10 -> daily loss 3.20 and a HALT."""
    g = _gate(tmp_path)
    _fill(g, "f1", DAY1, "BUY_YES", 4_000_000, 900_000)
    t_rearm = DAY1 + timedelta(minutes=5)
    g.halt("operator_stop", "x", now=DAY1 + timedelta(minutes=2))
    g.rearm("ok", OK, LossView(Usd(0.0), Usd(0.0), t_rearm), 0, t_rearm,
            pnl_micros=g.pnl_micros(_book(0.90, t_rearm), t_rearm))
    now = DAY1 + timedelta(minutes=20)  # 00:10 UTC the next day
    book = _book(0.10, now)
    lv = g.loss_view(book, now)
    assert lv.daily_usd == pytest.approx(3.20) and lv.session_usd == pytest.approx(3.20)
    g.check([], view(), FakeFeeds(), lv, now)  # type: ignore[arg-type]
    assert g.state() == (TradingState.HALTED, "daily_loss")


def test_day_window_starts_at_the_first_tick_after_midnight(tmp_path: Path) -> None:
    """The first tick on a new UTC day writes one `loss_day` event with L; a position carried over midnight loses
    only what it loses after the start. A second tick the same day writes nothing; a restart rebuilds the window."""
    g = _gate(tmp_path)
    _fill(g, "f1", DAY1, "BUY_YES", 4_000_000, 900_000)
    mid = datetime(2026, 12, 6, 0, 0, 5, tzinfo=UTC)
    book = _book(0.50, mid)  # fell 40c before midnight: 1.60 belongs to yesterday
    assert g.start_day(book, mid) is True
    assert g.start_day(book, mid + timedelta(seconds=10)) is False
    (ev,) = g.store.events("loss_day")
    assert ev.data["day"] == "2026-12-06"
    later = mid + timedelta(minutes=10)
    assert g.loss_view(_book(0.30, later), later).daily_usd == pytest.approx(0.80)  # 4 x 20c since the start
    again = RiskGate(P, g.store)
    assert again.loss_view(_book(0.30, later), later).daily_usd == pytest.approx(0.80)
    assert again.start_day(_book(0.30, later), later) is False


def test_session_window_is_the_rearm_snapshot(tmp_path: Path) -> None:
    """Session loss = L(now) - L at the last rearm; a loss before the rearm is not in the new session."""
    g = _gate(tmp_path)
    _fill(g, "f1", DAY1, "BUY_YES", 1_000_000, 500_000)
    g.halt("operator_stop", "x", now=DAY1)
    t = DAY1 + timedelta(minutes=1)
    book = _book(0.30, t)  # 20c down before the rearm
    g.rearm("ok", OK, LossView(Usd(0.0), Usd(0.2), t), 0, t, pnl_micros=g.pnl_micros(book, t))
    t2 = t + timedelta(seconds=5)
    lv = g.loss_view(_book(0.25, t2), t2)
    assert lv.session_usd == pytest.approx(0.05) and lv.daily_usd == pytest.approx(0.25)


def test_realized_session_loss_can_be_rearmed_while_daily_is_under_the_stop(tmp_path: Path) -> None:
    """F2: a session stop hit (flat book, realized -2.0) never blocks the rearm; the daily stop does."""
    g = _gate(tmp_path)
    t = DAY1 - timedelta(hours=2)
    _fill(g, "f1", t, "BUY_YES", 4_000_000, 900_000)
    _fill(g, "f2", t, "BUY_NO", 4_000_000, 600_000)  # flat; realized -2.0
    g.halt("session_loss", "x", now=t)
    later = t + timedelta(hours=1)
    lv = g.loss_view(PriceBook(), later)
    assert lv.session_usd == pytest.approx(2.0) and lv.daily_usd == pytest.approx(2.0)
    g.rearm("ok", OK, lv, 0, later, pnl_micros=g.pnl_micros(PriceBook(), later))
    assert g.state()[0] == TradingState.ACTIVE
    # the new session starts at zero, and REDUCING (50% of the session stop) applies to it
    assert g.loss_view(PriceBook(), later).session_usd == 0.0
    g.halt("operator_stop", "y", now=later)
    with pytest.raises(RearmRefused, match="daily"):
        g.rearm("ok", OK, LossView(Usd(0.0), Usd(3.0), later), 0, later)  # daily loss at its stop


def test_new_session_reducing_at_half_the_stop(tmp_path: Path) -> None:
    g = _gate(tmp_path)
    t = DAY1
    g.halt("session_loss", "x", now=t)
    g.rearm("ok", OK, LossView(Usd(0.0), Usd(0.0), t), 0, t, pnl_micros=0)
    _fill(g, "f1", t, "BUY_YES", 2_000_000, 500_000)  # 2 shares at 50c
    now = t + timedelta(seconds=30)
    lv = g.loss_view(_book(0.0, now), now)  # exactly -1.00: half of the USD 2 session stop
    g.check([], view(), FakeFeeds(), lv, now)  # type: ignore[arg-type]
    assert g.state() == (TradingState.REDUCING, "session_loss")
