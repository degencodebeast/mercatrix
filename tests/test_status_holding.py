"""Ticket 32: /status carries `holding_usd` per market: the R129 exposure of the ledger view the tick already has (the
basis of capital_used_usd). Optional end field; a display value that never stops a tick."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from test_tick import NOW, _build, use_hold_strategy
from walking_feeds import use_recorded_feeds

from mercatrix.agent import HOLDING_MAX_MARKETS, holding_status
from mercatrix.domain import LedgerView, MarketId, OwnOrder, Status, Usd
from mercatrix.walking_path import WALKING_MARKET


def _view(orders: tuple[OwnOrder, ...] = (), inventory: dict[MarketId, Usd] | None = None) -> LedgerView:
    return LedgerView(orders=orders, inventory=inventory or {}, repricing={})


def test_holding_usd_is_the_last_optional_status_field() -> None:
    fields = dataclasses.fields(Status)
    assert fields[-1].name == "holding_usd" and fields[-2].name == "ref_prices"
    assert fields[-1].default_factory is dict  # type: ignore[comparison-overlap]


def test_holding_is_the_exposure_of_the_view_per_market() -> None:
    m1, m2, m3 = MarketId("m-1"), MarketId("m-2"), MarketId("m-3")
    view = _view(inventory={m1: Usd(1.25), m3: Usd(-0.5)})  # |position|: 1.25 and 0.5
    out = holding_status(view, [m1, m2])
    assert out == {"m-1": 1.25, "m-2": 0.0, "m-3": 0.5}  # open markets plus a market with only a position
    assert out["m-1"] == float(view.exposure(m1))  # the capital_used basis, per market
    assert sum(out.values()) == pytest.approx(float(view.exposure()))


def test_a_raising_view_gives_an_empty_dict() -> None:
    class Bad:
        def __init__(self) -> None:
            self.inventory: dict[MarketId, Usd] = {}
            self.orders: tuple[OwnOrder, ...] = ()

        def exposure(self, market: MarketId | None = None) -> Usd:
            raise ArithmeticError("broken view")

    assert holding_status(Bad(), [MarketId("m-1")]) == {}  # type: ignore[arg-type]
    assert holding_status(None, [MarketId("m-1")]) == {}  # type: ignore[arg-type]


def test_max_markets_keeps_the_status_small_and_the_largest_holdings() -> None:
    ids = [MarketId(f"01a21f39-d771-70ef-944d-{i:012d}") for i in range(300)]
    inv = {m: Usd(0.01 * (i + 1)) for i, m in enumerate(ids)}
    out = holding_status(_view(inventory=inv), ids)
    assert len(out) == HOLDING_MAX_MARKETS
    assert str(ids[-1]) in out and str(ids[0]) not in out  # the largest holdings stay
    assert len(json.dumps(out)) < 2500


def test_tick_status_has_holding_and_a_failing_one_never_stops_the_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                         no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.tick(NOW)
    data = next(iter(ag.store.events("status"))).data
    assert str(WALKING_MARKET) in data["holding_usd"] and data["holding_usd"][str(WALKING_MARKET)] == 0.0
    assert len(json.dumps(data)) < 8192

    real = LedgerView.exposure

    def boom(self: LedgerView, market: MarketId | None = None) -> Usd:
        if market is not None:
            raise ArithmeticError("per-market exposure is broken")
        return real(self, market)

    monkeypatch.setattr(LedgerView, "exposure", boom)
    ag.tick(NOW)  # does not raise
    last = list(ag.store.events("status"))[-1].data
    assert last["holding_usd"] == {} and "capital_used_usd" in last

