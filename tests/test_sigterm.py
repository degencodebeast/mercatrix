"""R114: SIGTERM (Docker stop, a Coolify redeploy) and SIGINT end the run loop, sweep own orders, write the `state`
record with cz=shutdown and exit 0. A real subprocess of agent.main() (tests/sigterm_driver.py)."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import PAPER_POLICY

from mercatrix.hcslog import read_paper_log

DRIVER = Path(__file__).resolve().parent / "sigterm_driver.py"


def _env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "HOME", "TMPDIR")}
    pol = tmp_path / "policy.paper.toml"  # R3: the real preflight FAILs on a writable Policy file
    shutil.copy(PAPER_POLICY, pol)
    pol.chmod(0o444)
    env.update(POLICY_PATH=str(pol), STORE_PATH=str(tmp_path / "s.db"), JSONL_PATH=str(tmp_path / "r.jsonl"),
               HEDERA_NETWORK="testnet", MIRROR_BASE_URL="https://mirror.invalid", HEDERA_ACCOUNT_ID="0.0.1",
               EVM_ADDRESS="0x" + "0" * 40, PYTHONUNBUFFERED="1")
    return env


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_sigterm_sweeps(tmp_path: Path, sig: signal.Signals) -> None:
    proc = subprocess.Popen([sys.executable, str(DRIVER)], env=_env(tmp_path), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None
        deadline = time.monotonic() + 40
        line = ""
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if line.startswith("TICK") or not line:
                break
        assert line.startswith("TICK"), proc.stderr.read() if proc.stderr else line
        assert int(line.split()[1]) == 2  # both legs rest when the signal comes
        proc.send_signal(sig)
        out, err = proc.communicate(timeout=40)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    last = json.loads(out.strip().splitlines()[-1])
    assert last == {"rc": 0, "resting": 0}
    recs = [json.loads(r) for _, r in read_paper_log(str(tmp_path / "r.jsonl"))]
    states = [r for r in recs if r["k"] == "state"]
    assert [(s["cz"], s["to"]) for s in states] == [("shutdown", "HALTED")]
