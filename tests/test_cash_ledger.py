"""R100: the cash ledger folds `cash_baseline`, the deduped `cash_adjust_request` events and the fills (ticket 4b)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from test_preflight import ag  # noqa: F401 (fixture)
from test_tick import NOW

from mercatrix import agent as agent_mod
from mercatrix import risk as risk_mod
from mercatrix.domain import Usd, usd_micros
from mercatrix.store import SqliteStore, StoreEvent


def _adjust(ag: Any, rid: str, usd: float, at_s: int = 0) -> None:
    ag.store.append(StoreEvent("cash_adjust_request", NOW + timedelta(seconds=at_s),
                               {"request_id": rid, "usd": usd, "reason": "top-up"}))


def _fill(ag: Any, fid: str, shares: int, price: int, fee: float = 0.0) -> None:
    ag.store.append(StoreEvent("fill", NOW, {"fill_id": fid, "intent": "i-1", "market": "m-1", "side": "BUY_YES",
                                             "shares": shares, "price": price, "fee_usd": fee}))


def _restart(ag: Any) -> Any:
    return agent_mod.build(ag.rt, ag.signer._secrets)


def test_cash_baseline_once(ag: Any) -> None:
    """R100: written at the first start from the mirror-node balance; a second start and a restart add none."""
    assert risk_mod.cash_ledger(ag.store) is None
    assert agent_mod.preflight_gate(ag, False, NOW) == 0
    ag.chain.usdc = Usd(9.0)
    assert agent_mod.preflight_gate(ag, False, NOW + timedelta(seconds=5)) != 0  # 9.0 against the ledger's 4.4
    again = _restart(ag)
    ag.chain.usdc = Usd(4.4)
    assert agent_mod.preflight_gate(again, False, NOW + timedelta(seconds=9)) == 0
    (b,) = list(again.store.events("cash_baseline"))
    assert b.data["usdc"] == 4.4


def test_cash_adjust_folded_once(ag: Any) -> None:
    """R100: one request over 6 ticks and a restart counts once; the same request_id appended twice counts once."""
    agent_mod.preflight_gate(ag, False, NOW)
    ag.startup()
    _adjust(ag, "a-1", 1.5)
    for i in range(6):
        ag.tick(NOW + timedelta(seconds=10 * (i + 1)))
    led = risk_mod.cash_ledger(ag.store)
    assert led is not None and usd_micros(led.adjustments_usdc) == 1_500_000
    again = _restart(ag)
    _adjust(again, "a-1", 1.5, 70)  # the same request_id a second time
    led = risk_mod.cash_ledger(again.store)
    assert led is not None and usd_micros(led.adjustments_usdc) == 1_500_000
    assert usd_micros(led.expected_usdc) == 5_900_000
    _adjust(again, "a-2", -0.4, 71)
    led = risk_mod.cash_ledger(again.store)
    assert led is not None and usd_micros(led.adjustments_usdc) == 1_100_000


def test_cash_adjust_before_restart_passes_preflight(ag: Any) -> None:
    """R100: an adjustment written before a restart is seen at once; preflight passes when the balance matches it."""
    assert agent_mod.preflight_gate(ag, False, NOW) == 0
    _adjust(ag, "a-1", 1.0, 1)
    again = _restart(ag)
    assert agent_mod.preflight_gate(again, False, NOW + timedelta(seconds=9)) != 0  # balance not topped up yet
    again.chain.usdc = Usd(5.4)
    assert agent_mod.preflight_gate(again, False, NOW + timedelta(seconds=20)) == 0


def test_cash_ledger_after_restart(ag: Any) -> None:
    """R100: baseline 4.4, a fill of 2 shares at 45c with USD 0.01 fee, an adjustment: the same ledger after a restart."""
    agent_mod.preflight_gate(ag, False, NOW)
    _fill(ag, "f-1", 2_000_000, 450_000, 0.01)
    _adjust(ag, "a-1", 0.5)
    before = risk_mod.cash_ledger(ag.store)
    again = _restart(ag)
    after = risk_mod.cash_ledger(again.store)
    assert before == after and after is not None
    assert usd_micros(after.expected_usdc) == 4_400_000 + 500_000 - 900_000 - 10_000
    assert isinstance(again.store, SqliteStore)
