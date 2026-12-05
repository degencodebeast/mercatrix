"""R112 run id and R48 short ref on the record log (Q-01b-1 A, Q-01b-2 A)."""

from __future__ import annotations

import ast
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import PAPER_POLICY, REPO_ROOT
from test_tick import use_hold_strategy
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix.hcslog import JsonlLog, make_record_log, read_paper_log
from mercatrix.policy import load_policy
from mercatrix.records import run_ref
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.web import get_records

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
RUN = "01a21f39-d771-70ef-944d-5abc2cf85d99"


def _rt(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid",
        cors_origin=None,
    )


def _records(path: str) -> list[dict[str, Any]]:
    return [r for _, rec in read_paper_log(path) if (r := json.loads(rec))["k"] != "identity"]  # identity: ticket 5


def _short(uaid: str) -> str:
    return hashlib.sha256(uaid.encode()).hexdigest()[:8]


def test_run_id_on_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    ag.startup()
    ag.tick(T0)
    ag.tick(T0 + timedelta(seconds=10))
    recs = _records(ag.rt.jsonl_path)
    assert [r["k"] for r in recs] == ["config", "hold"]  # R50: the second Hold repeats the first
    cfg = recs[0]
    assert cfg["run"] == ag.run_id
    assert cfg["ri"] == ag.run_id.replace("-", "")[-8:]
    assert {r["ri"] for r in recs} == {cfg["ri"]}
    # a second run in the same log gets its own ri on every one of its records
    ag2 = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    ag2.startup()
    ag2.tick(T0 + timedelta(seconds=20))
    recs2 = _records(ag.rt.jsonl_path)[2:]
    assert [r["k"] for r in recs2] == ["config", "hold"]
    assert recs2[0]["ri"] != cfg["ri"]
    assert {r["ri"] for r in recs2} == {recs2[0]["ri"]}


def test_status_has_ri(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    ag.startup()
    ag.tick(T0)
    cfg = _records(ag.rt.jsonl_path)[0]
    data = next(iter(ag.store.events("status"))).data
    assert data["ri"] == cfg["ri"] == run_ref(ag.run_id)
    assert data["run_id"] == cfg["run"]


def test_record_log_carries_uaid(tmp_path: Path) -> None:
    p, h = load_policy(str(PAPER_POLICY))
    uaid = "uaid:paper:" + RUN
    log = make_record_log(p, None, None, str(tmp_path / "r.jsonl"), uaid)
    assert log.commit_policy(p, h, RUN).status == "SUCCESS"
    cfg = _records(str(tmp_path / "r.jsonl"))[0]
    assert cfg["k"] == "config"
    assert cfg["id"] == _short(uaid)
    assert (cfg["ph"], cfg["run"], cfg["ri"]) == (h, RUN, "2cf85d99")
    assert log.latest_config_hash() == h


def test_paper_uaid_labelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    assert ag.uaid == "uaid:paper:" + ag.run_id
    assert not ag.uaid.startswith("uaid:aid:")
    ag.startup()
    ag.tick(T0)
    ag.tick(T0 + timedelta(seconds=10))
    # same within the run: every record's short ref and every status event name this uaid
    assert {r["id"] for r in _records(ag.rt.jsonl_path)} == {_short(ag.uaid)}
    assert {e.data["uaid"] for e in ag.store.events("status")} == {ag.uaid}


def test_web_records_view_needs_no_uaid(tmp_path: Path) -> None:
    """Readers (web GET /records, kit status) read the log with no uaid and never build a record log."""
    p, h = load_policy(str(PAPER_POLICY))
    path = str(tmp_path / "r.jsonl")
    JsonlLog(path, "uaid:paper:" + RUN).commit_policy(p, h, RUN)
    out = get_records(p, path)
    assert out is not None and [r["rec"]["k"] for r in out] == ["config"]  # type: ignore[index]
    for rel in ("web.py", "kit.py"):
        tree = ast.parse((REPO_ROOT / "src" / "mercatrix" / rel).read_text())
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        assert not names & {"make_record_log", "JsonlLog", "HcsLog"}, rel
