"""R89, R93 (recorded-feed form, no Docker): `kit init` then `kit start` in PAPER, 3 ticks, first record k=config,
GET /records shows the rows. Live feeds and the Docker run are separate Verify steps (scripts/paper_smoke.py)."""

from __future__ import annotations

import json
import time
from datetime import timedelta
from pathlib import Path

import pytest
from test_tick import NOW
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import kit
from mercatrix.policy import load_policy
from mercatrix.web import get_records

R89_LIMIT_S = 300.0


def test_paper_init_to_start_three_ticks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    clone = tmp_path / "clone"
    jsonl = tmp_path / "records.jsonl"
    for k, v in {"HEDERA_NETWORK": "testnet", "MIRROR_BASE_URL": "https://mirror.invalid",
                 "HEDERA_ACCOUNT_ID": "0.0.1234", "EVM_ADDRESS": "0x" + "ab" * 20,
                 "STORE_PATH": str(tmp_path / "store.db"), "JSONL_PATH": str(jsonl),
                 "POLICY_PATH": str(clone / "policy.toml")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HEDERA_OPERATOR_KEY", raising=False)

    def three_ticks(self: agent_mod.Agent) -> None:
        t0 = NOW  # fixed: the walking market closes 2026-12-16, a real clock would age out of it
        for i in range(3):
            self.tick(t0 + timedelta(seconds=i * self.policy.tick_s))

    monkeypatch.setattr(agent_mod.Agent, "run", three_ticks)
    t = time.monotonic()
    assert kit.main(["init", "--dir", str(clone)]) == 0
    assert kit.main(["start"]) == 0
    elapsed = time.monotonic() - t
    print(f"R89 init -> start (recorded feeds): {elapsed:.2f} s")
    assert elapsed < R89_LIMIT_S
    lines = [json.loads(ln) for ln in jsonl.read_text().splitlines() if ln.strip()]
    # Until ticket 4a the RiskGate is a stub that drops every Quote, so the log may hold only the config record;
    # the 3 ticks show as 3 status events in the Store.
    from mercatrix.store import SqliteStore

    store = SqliteStore(str(tmp_path / "store.db"))
    assert len(list(store.events("status"))) == 3
    store.close()
    first = lines[0].get("rec", lines[0])
    assert (json.loads(first) if isinstance(first, str) else first)["k"] == "config"
    p, _ = load_policy(str(clone / "policy.toml"))
    got = get_records(p, str(jsonl))  # the body of GET /records (R103)
    assert got is not None
    assert got[0]["rec"]["k"] == "config" and len(got) == len(lines)
