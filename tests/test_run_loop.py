"""R124 basic run loop; R125 `python -m mercatrix.agent` entry point (ADR 0008)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import PAPER_POLICY, REPO_ROOT
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def _rt(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid",
        cors_origin=None,
    )


class FakeClock:
    """Time moves only when the loop waits. The 3rd wait asks the loop to stop."""

    def __init__(self, stop_after: int) -> None:
        self.now = T0
        self.waits: list[float] = []
        self.stop_after = stop_after

    def clock(self) -> datetime:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)
        return len(self.waits) >= self.stop_after


def test_run_loop_ticks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    fake = FakeClock(stop_after=3)
    ag.clock, ag.wait = fake.clock, fake.wait
    ag.startup()
    ag.run()
    ev = list(ag.store.events("status"))
    assert len(ev) == 3
    step = timedelta(seconds=ag.policy.tick_s)
    assert [e.at for e in ev] == [T0, T0 + step, T0 + 2 * step]
    assert fake.waits == [ag.policy.tick_s] * 3


def test_run_loop_late_tick_no_burst(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """A tick that runs past its period starts the next one at once, then the schedule goes on from there."""
    use_recorded_feeds(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    fake = FakeClock(stop_after=3)
    ag.clock, ag.wait = fake.clock, fake.wait
    real_tick = ag.tick
    late = timedelta(seconds=ag.policy.tick_s * 2.5)

    def slow_first(now: datetime) -> object:
        out = real_tick(now)
        if fake.now == T0:
            fake.now += late
        return out

    ag.tick = slow_first  # type: ignore[method-assign]
    ag.run()
    assert fake.waits == [0.0, ag.policy.tick_s, ag.policy.tick_s]


def test_run_loop_stop_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    ag.stop_loop()
    ag.run()
    assert list(ag.store.events("status")) == []


def test_agent_module_runs() -> None:
    """R125: the entry point runs from the src import root alone (no install, no build backend)."""
    env = {"PYTHONPATH": str(REPO_ROOT / "src")}
    if "SYSTEMROOT" in os.environ:  # Windows needs it; harmless elsewhere
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    out = subprocess.run(
        [sys.executable, "-m", "mercatrix.agent", "--help"], env=env, capture_output=True, text=True, timeout=60,
        cwd=str(REPO_ROOT.parent), check=False,
    )
    assert out.returncode == 0, out.stderr
    assert "python -m mercatrix.agent" in out.stdout
    assert "--commit-policy" in out.stdout
