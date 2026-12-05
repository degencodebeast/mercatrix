"""W-docker follow-up: a Prism read error at startup never crash-loops the container. Bounded backoff, then the agent
stays up HALTED with cause `startup_read_failed`, shown in /status."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from test_tick import _build, _records
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import venue as venue_mod
from mercatrix.domain import TradingState


def _agent_with_dead_prism(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[agent_mod.Agent, list[str]]:
    use_recorded_feeds(monkeypatch)
    seen: list[str] = []
    monkeypatch.setattr(venue_mod, "PAPER_READ_TRANSPORT",
                        lambda: httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(500)))
    return _build(tmp_path), seen


def test_startup_read_failure_halts_after_bounded_backoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                          no_network: None) -> None:
    ag, seen = _agent_with_dead_prism(tmp_path, monkeypatch)
    waits: list[float] = []
    ag.wait = lambda s: waits.append(s) or False  # type: ignore[assignment,func-returns-value]
    ag.startup()  # does not raise
    assert waits == list(agent_mod.STARTUP_READ_BACKOFF_S)  # bounded: one wait between two tries
    assert len(seen) == len(waits) + 1  # one GetMarkets try per attempt, then no more
    recs = _records(tmp_path)
    assert [r["k"] for r in recs] == ["config", "state"]  # config once, not once per try
    assert recs[1]["cz"] == "startup_read_failed"


def test_halted_agent_stays_up_and_status_shows_the_cause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                          no_network: None) -> None:
    ag, seen = _agent_with_dead_prism(tmp_path, monkeypatch)
    ag.wait = lambda s: False  # type: ignore[assignment,return-value]
    ag.startup()
    calls = len(seen)
    idle = [0]

    def wait(s: float) -> bool:
        idle[0] += 1
        return idle[0] >= 3  # stop after three idle waits

    ag.wait = wait  # type: ignore[assignment]
    ag.run()  # returns by itself when stopped: it neither crashes nor reads Prism
    assert len(seen) == calls
    statuses = [e.data for e in ag.store.events("status")]
    assert len(statuses) >= 2
    assert {s["trading_state"] for s in statuses} == {TradingState.HALTED.value}
    assert {s["cause"] for s in statuses} == {"startup_read_failed"}


def test_startup_read_failure_stop_during_backoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   no_network: None) -> None:
    """SIGTERM during the backoff ends the waits at once; the agent is still HALTED, never a traceback."""
    ag, seen = _agent_with_dead_prism(tmp_path, monkeypatch)
    ag.wait = lambda s: True  # type: ignore[assignment,return-value]
    ag.startup()
    assert len(seen) == 1
    assert _records(tmp_path)[-1]["cz"] == "startup_read_failed"
