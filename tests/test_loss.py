"""R96: loss marked to the fair price F inside RiskGate.loss_view, read from the Store fills (ticket 4b)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import PAPER_POLICY
from test_tick import NOW
from test_tick_risk import paper  # noqa: F401 (fixture)

from mercatrix import pricer as pricer_mod
from mercatrix.domain import FairPrice, MarketId, Prob, TradingState
from mercatrix.policy import load_policy
from mercatrix.pricer import PriceBook, u_at_age
from mercatrix.risk import RiskGate
from mercatrix.store import SqliteStore, StoreEvent
from mercatrix.walking_path import WALKING_MARKET

M = MarketId("m-1")
POLICY = load_policy(str(PAPER_POLICY))[0]


def _gate(tmp_path: Path, name: str = "s.db") -> RiskGate:
    return RiskGate(POLICY, SqliteStore(str(tmp_path / name)))


def _fill(g: RiskGate, fid: str, side: str = "BUY_YES", shares: int = 1_000_000, price: int = 500_000,
          fee: float = 0.0, market: str = M, at_s: int = 0) -> None:
    g.store.append(StoreEvent("fill", NOW + timedelta(seconds=at_s), {
        "fill_id": fid, "intent": "i-" + fid, "market": market, "side": side, "shares": shares, "price": price,
        "fee_usd": fee}))


def _f(fair: float, at_s: int = 0, u: float = 0.05, market: str = M) -> FairPrice:
    return FairPrice(MarketId(market), Prob(fair), Prob(u), 0.001, (), NOW + timedelta(seconds=at_s))


def test_loss_mark_to_fair(tmp_path: Path) -> None:
    """A fill at F gives loss 0 (share cost is not loss); F 10c against a one-share (USD 1 face) long: about 0.10."""
    g = _gate(tmp_path)
    _fill(g, "f1")  # 1 share bought at 50c
    book = PriceBook()
    book.update(_f(0.50))
    assert g.loss_view(book, NOW).session_usd == 0.0
    book.update(_f(0.40, 1))
    lv = g.loss_view(book, NOW + timedelta(seconds=1))
    assert lv.session_usd == pytest.approx(0.10) and lv.daily_usd == pytest.approx(0.10)
    book.update(_f(0.80, 2))
    assert g.loss_view(book, NOW + timedelta(seconds=2)).session_usd == 0.0  # a gain is not a negative loss


def test_loss_includes_fees_and_a_short(tmp_path: Path) -> None:
    g = _gate(tmp_path)
    _fill(g, "f1", "BUY_NO", price=400_000, fee=0.02)  # short YES: sold at 60c (YES-equivalent)
    book = PriceBook()
    book.update(_f(0.70))
    assert g.loss_view(book, NOW).session_usd == pytest.approx(0.10 + 0.02)  # YES rose 10c against the short


def test_loss_view_missing_f_is_conservative(tmp_path: Path) -> None:
    """Stale F: mark = F_last - 2u(age) for a long, + 2u(age) for a short, clipped to [0, 1]; never seen: the bound."""
    g = _gate(tmp_path)
    _fill(g, "f1")
    book = PriceBook()
    f = _f(0.50)
    book.update(f)
    now = NOW + timedelta(minutes=10)
    widen = 2.0 * u_at_age(f, 600.0, POLICY)
    assert widen > 0
    assert g.loss_view(book, now).session_usd == pytest.approx(widen)
    short = _gate(tmp_path, "short.db")  # a second gate on its own Store
    _fill(short, "s1", "BUY_NO")
    assert short.loss_view(book, now).session_usd == pytest.approx(widen)
    # never had an F: the adverse bound (0c long, 100c short)
    assert g.loss_view(PriceBook(), now).session_usd == pytest.approx(0.50)
    assert short.loss_view(PriceBook(), now).session_usd == pytest.approx(0.50)


def test_loss_view_long_stale_grows(tmp_path: Path) -> None:
    g = _gate(tmp_path)
    _fill(g, "f1")
    book = PriceBook()
    book.update(_f(0.50))
    ten = g.loss_view(book, NOW + timedelta(minutes=10)).session_usd
    three_h = g.loss_view(book, NOW + timedelta(hours=3)).session_usd
    assert 0.0 < ten < three_h <= 0.50  # strictly worse; the mark stays inside [0, 1]


def test_session_window_resets_at_rearm(tmp_path: Path) -> None:
    """The session window starts at the last rearm (its L); the day keeps the whole loss (daily stop)."""
    g = _gate(tmp_path)
    _fill(g, "f1")
    g.store.append(StoreEvent("rearm", NOW + timedelta(seconds=5), {"epoch": 1, "pnl_micros": -100_000}))
    book = PriceBook()  # L at the rearm was -0.10 (F 40c); the session counts from there
    book.update(_f(0.40, 10))
    lv = g.loss_view(book, NOW + timedelta(seconds=10))
    assert lv.session_usd == 0.0 and lv.daily_usd == pytest.approx(0.10)


def _quote_f(monkeypatch: pytest.MonkeyPatch, fair: float | None) -> None:
    def fake(market: MarketId, ids: Any, quotes: Any, prev: Any, now: Any, p: Any) -> FairPrice | None:
        if fair is None or market != WALKING_MARKET:
            return None
        return FairPrice(market, Prob(fair), Prob(0.02), 0.001, (), now)

    monkeypatch.setattr(pricer_mod, "fair_price", fake)


def test_loss_stop_fires_through_tick(paper: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Real Store fills and a moved F: the session loss stop HALTs through agent.tick; the HALT state record says so."""
    ag, _ = paper
    _quote_f(monkeypatch, 0.60)
    ag.store.append(StoreEvent("fill", NOW, {"fill_id": "f1", "intent": "i-1", "market": WALKING_MARKET,
                                             "side": "BUY_YES", "shares": 8_000_000, "price": 600_000,
                                             "fee_usd": 0.0}))
    ag.tick(NOW + timedelta(seconds=10))
    assert ag.risk.state()[0] == TradingState.ACTIVE  # F at the fill price: no loss
    _quote_f(monkeypatch, 0.30)
    ag.tick(NOW + timedelta(seconds=20))  # 8 shares x 30c = USD 2.40 >= the USD 2 session stop
    assert ag.risk.state() == (TradingState.HALTED, "session_loss")
    ev = [e for e in ag.store.events("state_change") if e.data["to"] == "HALTED"]
    assert ev and ev[-1].data["cz"] == "session_loss"


def test_scene6_stale_btc_stays_active(paper: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """A USD 1 long whose F is 10 min old: a small loss, the account stays ACTIVE."""
    ag, _ = paper
    ag.prices.update(FairPrice(WALKING_MARKET, Prob(0.50), Prob(0.05), 0.001, (), NOW - timedelta(minutes=10)))
    _quote_f(monkeypatch, None)
    ag.store.append(StoreEvent("fill", NOW, {"fill_id": "f1", "intent": "i-1", "market": WALKING_MARKET,
                                             "side": "BUY_YES", "shares": 2_000_000, "price": 500_000,
                                             "fee_usd": 0.0}))
    ag.tick(NOW)
    lv = ag.risk.loss_view(ag.prices, NOW)
    assert 0.0 < lv.session_usd < 1.0
    assert ag.risk.state() == (TradingState.ACTIVE, None)
