"""Ticket 30 fix 4a: the startup/shutdown/stop sweep (cancel_all_and_wait) works with the mirror wait: it polls the
waiting step 2s every round, a wait does not use up a send, and it keeps polling to its time cap."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from test_cancel_step2_limits import NOT_YET
from test_cancel_step2_wait import TICK_NOW, _agent

from mercatrix.executor import cancel_all_and_wait
from mercatrix.venue.fake import FakeChain


def _sweep(ag: object, timeout_s: float = 60.0) -> int:
    t = [TICK_NOW]
    ag.ex.clock = lambda: t[0]  # type: ignore[attr-defined]
    ag.ex.sleep = lambda s: t.__setitem__(0, t[0] + timedelta(seconds=s))  # type: ignore[attr-defined]
    return cancel_all_and_wait(ag.read, ag.ex, ag.rt.evm_address or "", 2, timeout_s)  # type: ignore[attr-defined]


@pytest.mark.parametrize("lag", [0, 2, 3, 4, 6, 10])
def test_sweep_clears_the_book_whatever_the_mirror_lag(lag: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       no_network: None) -> None:
    chain = FakeChain(mirror_lag_checks=lag)
    ag, fake, _ = _agent(tmp_path, monkeypatch, chain)
    placed = [p.tx_id for p in fake.places]
    assert len(placed) == 2
    assert _sweep(ag) == 0  # nothing of ours left on the book, within the cap
    assert sorted(chain.cancelled) == sorted(placed)  # step 1 once per order
    assert sorted(fake.cancels) == sorted(placed)  # step 2 once per order (no NOT-YET here)


def test_sweep_not_yet_keeps_the_caps_and_ends_at_its_time_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                              no_network: None) -> None:
    chain = FakeChain()
    ag, fake, _ = _agent(tmp_path, monkeypatch, chain)
    fake.cancel_error = (2, NOT_YET)
    left = _sweep(ag, timeout_s=60.0)
    assert left == 2 and len(fake.cancels) <= 12  # at most 6 step-2 sends per order, then stopped
    assert all(fake.cancels.count(p.tx_id) <= 6 for p in fake.places)
    assert sorted(chain.cancelled) == sorted(p.tx_id for p in fake.places)  # step 1 once each
