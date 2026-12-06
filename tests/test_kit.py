"""Ticket 6, R105 and R125: the kit CLI. Requests carry ids; init never signs; the wrapper runs."""

from __future__ import annotations

import ast
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import PAPER_POLICY, REPO_ROOT

from mercatrix import kit
from mercatrix.store import SqliteStore
from mercatrix.venue.fake import FakeChain
from mercatrix.venue.signer import AllowlistSigner

ENV = {
    "HEDERA_NETWORK": "testnet",
    "MIRROR_BASE_URL": "https://mirror.invalid",
    "HEDERA_ACCOUNT_ID": "0.0.1234",
    "EVM_ADDRESS": "0x" + "ab" * 20,
}


@pytest.fixture
def kit_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    store = tmp_path / "store.db"
    monkeypatch.setenv("POLICY_PATH", str(PAPER_POLICY))
    monkeypatch.setenv("STORE_PATH", str(store))
    monkeypatch.setenv("JSONL_PATH", str(tmp_path / "records.jsonl"))
    monkeypatch.delenv("HEDERA_OPERATOR_KEY", raising=False)
    return store


def _events(path: Path, kind: str) -> list[dict[str, object]]:
    s = SqliteStore(str(path))
    try:
        return [e.data for e in s.events(kind)]  # type: ignore[arg-type]
    finally:
        s.close()


def test_cash_adjust_cli(kit_env: Path) -> None:
    """R105: agent stopped or running makes no difference (no lock branch): one request, one id, each call."""
    assert kit.main(["cash-adjust", "--usd", "1.5", "--reason", "top-up"]) == 0
    holder = SqliteStore(str(kit_env))  # a second open connection stands for a running agent
    assert kit.main(["cash-adjust", "--usd", "-0.25", "--reason", "fee refund"]) == 0
    holder.close()
    got = _events(kit_env, "cash_adjust_request")
    assert [(g["usd"], g["reason"]) for g in got] == [(1.5, "top-up"), (-0.25, "fee refund")]
    assert len({g["request_id"] for g in got}) == 2
    assert all(isinstance(g["request_id"], str) and g["request_id"] for g in got)


def test_cash_adjust_refuses_zero_and_nan(kit_env: Path) -> None:
    for bad in ("0", "nan", "inf"):
        assert kit.main(["cash-adjust", "--usd", bad, "--reason", "x"]) == 2
    assert _events(kit_env, "cash_adjust_request") == []


def test_cli_requests_have_ids(kit_env: Path) -> None:
    assert kit.main(["stop", "--reason", "pause"]) == 0
    assert kit.main(["stop", "--reason", "pause"]) == 0  # same words twice: still two requests
    assert kit.main(["rearm", "--reason", "checked the venue"]) == 0
    stops = _events(kit_env, "stop_request")
    rearms = _events(kit_env, "rearm_request")
    assert len(stops) == 2 and len(rearms) == 1
    ids = [d["request_id"] for d in stops + rearms]
    assert len(set(ids)) == 3 and all(isinstance(i, str) and i for i in ids)
    assert {d["source"] for d in stops + rearms} == {"cli"}  # Q-04a-1b contract
    assert [d["reason"] for d in stops] == ["pause", "pause"]
    assert rearms[0]["reason"] == "checked the venue"


def test_init_never_signs(tmp_path: Path, kit_env: Path, monkeypatch: pytest.MonkeyPatch,
                          capsys: pytest.CaptureFixture[str]) -> None:
    """R105, F8: init prints the approve command and makes no chain write and no signature."""
    calls: list[str] = []
    monkeypatch.setattr(FakeChain, "approve_usdc", lambda *a, **k: calls.append("approve"))
    monkeypatch.setattr(AllowlistSigner, "sign", lambda *a, **k: calls.append("sign"))
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", "0x" + "11" * 32)
    kit.main(["init", "--dir", str(tmp_path / "clone")])
    out = capsys.readouterr().out
    assert calls == []
    assert "python -m mercatrix.ops approve --usd" in out and "--yes" in out
    assert "0x" + "11" * 32 not in out  # the key text never reaches the output


def test_init_template_read_only(tmp_path: Path, kit_env: Path) -> None:
    """R105: policy.toml is written only when absent, then read-only (0444, R3)."""
    d = tmp_path / "clone"
    assert kit.main(["init", "--dir", str(d)]) == 0
    target = d / "policy.toml"
    assert target.read_bytes() == PAPER_POLICY.read_bytes()
    assert stat.S_IMODE(target.stat().st_mode) == 0o444
    assert kit.main(["init", "--dir", str(d)]) == 0  # second run: nothing overwritten
    assert target.read_bytes() == PAPER_POLICY.read_bytes()
    target.chmod(0o644)
    edited = PAPER_POLICY.read_text() + "# edited by the operator\n"
    target.write_text(edited)
    target.chmod(0o444)
    assert kit.main(["init", "--dir", str(d)]) == 0
    assert target.read_text() == edited


def test_init_refuses_a_key_that_does_not_parse(tmp_path: Path, kit_env: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", "not-a-key-zzz")
    assert kit.main(["init", "--dir", str(tmp_path / "c")]) == 2
    assert "not-a-key-zzz" not in capsys.readouterr().err


def test_kit_module_runs() -> None:
    """R125: `python -m mercatrix.kit --help` with only PYTHONPATH set, and the ./kit wrapper."""
    env = {"PYTHONPATH": str(REPO_ROOT / "src"), "PATH": os.environ.get("PATH", "")}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    for cmd in ([sys.executable, "-m", "mercatrix.kit", "--help"], [str(REPO_ROOT / "kit"), "--help"]):
        out = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT.parent),
                             check=False)
        assert out.returncode == 0, out.stderr
        assert "init" in out.stdout and "cash-adjust" in out.stdout


def test_status_prints_last_status_event(kit_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert kit.main(["status", "--json"]) == 1  # no status yet
    assert kit.main(["status"]) == 1  # the human form too
    from datetime import UTC, datetime

    from mercatrix.store import StoreEvent

    s = SqliteStore(str(kit_env))
    s.append(StoreEvent("status", datetime.now(UTC), {"trading_state": "ACTIVE", "run_id": "r1"}))
    s.close()
    capsys.readouterr()
    assert kit.main(["status", "--json"]) == 0
    assert '"trading_state": "ACTIVE"' in capsys.readouterr().out


def test_status_json_golden(kit_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Ticket 27: the machine output of `kit status` is pinned byte for byte (`status --json`)."""
    from datetime import UTC, datetime

    from mercatrix.store import StoreEvent

    s = SqliteStore(str(kit_env))
    at = datetime(2026, 12, 6, 3, 23, 48, tzinfo=UTC)
    s.append(StoreEvent("status", at, {"trading_state": "ACTIVE", "run_id": "r1", "markets": [{"id": "m1", "fair": 0.33}]}))
    s.close()
    capsys.readouterr()
    assert kit.main(["status", "--json"]) == 0
    assert capsys.readouterr().out == (
        '{\n  "at": "2026-12-06T03:23:48+00:00",\n  "markets": [\n    {\n      "fair": 0.33,\n      "id": "m1"\n    }\n  ],\n'
        '  "run_id": "r1",\n  "trading_state": "ACTIVE"\n}\n'
    )


def test_agent_single_writer() -> None:
    """R82: web process code writes no trading kind to the Store (agent is the only writer of trading state)."""
    from mercatrix.web import WEB_KINDS

    assert WEB_KINDS == {"stop_request", "llm_spend"}
    src = REPO_ROOT / "src" / "mercatrix"
    for rel in ("web.py", "trypanel.py"):
        tree = ast.parse((src / rel).read_text())
        kinds = {n.args[0].value for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "StoreEvent" and n.args
                 and isinstance(n.args[0], ast.Constant)}
        assert kinds <= WEB_KINDS, (rel, kinds)
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not any(m.endswith(("executor", "prism_orders", "ledger", "risk")) for m in imported), rel


def test_init_permission_error_is_a_clear_message(tmp_path: Path, kit_env: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    """Gate 06 F6: a read-only directory (the image's /app) gives a message, not a traceback."""
    if os.geteuid() == 0:
        pytest.skip("root ignores directory modes")
    d = tmp_path / "ro"
    d.mkdir()
    d.chmod(0o555)
    try:
        assert kit.main(["init", "--dir", str(d)]) == 2
    finally:
        d.chmod(0o755)
    err = capsys.readouterr().err
    assert "cannot write" in err and "Traceback" not in err


def test_init_prints_the_approve_command_through_uv(tmp_path: Path, kit_env: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """Ticket 25: the printed approve line runs through uv, like the README and the run panel."""
    kit.main(["init", "--dir", str(tmp_path / "clone")])
    out = capsys.readouterr().out
    assert "uv run python -m mercatrix.ops approve --usd" in out
    assert " python -m mercatrix.ops approve" not in out.replace("uv run python -m", "")


def test_status_human_summary(kit_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Ticket 27: plain `kit status` is a short summary: no JSON, no ANSI when not a TTY, a missing field left out."""
    from datetime import UTC, datetime

    from mercatrix.store import StoreEvent

    s = SqliteStore(str(kit_env))
    at = datetime(2026, 12, 6, 3, 23, 48, tzinfo=UTC)
    s.append(StoreEvent("status", at, {
        "mode": "PAPER", "trading_state": "HALTED", "cause": "daily_loss", "breaker_trips": 2,
        "capital_used_usd": 1.5, "capital_cap_usd": 4.0, "loss_today_usd": 0.75, "open_orders": 2,
        "markets": [{"market": "0.0.12345678", "title": "HBAR above 30c", "last_kind": "reprice",
                     "last_code": "quote", "fair": 0.335, "u": 0.05, "our_bid": 280_000, "our_ask": None, "pulled": False},
                    {"market": "0.0.99999999"}]}))
    s.close()
    capsys.readouterr()
    assert kit.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "{" not in out and "\x1b" not in out
    lines = out.splitlines()
    assert lines[0].startswith("Mercatrix  PAPER  HALTED  (status ") and lines[0].endswith("03:23:48 UTC)")
    assert "money in use: USD 1.50 of USD 4.00 cap" in lines
    assert "loss today: USD 0.75" in lines
    assert "safety stops: cause daily_loss, breaker trips 2" in lines
    assert "open orders: 2" in lines
    row = next(x for x in lines if x.strip().startswith("12345678"))
    assert "HBAR above 30c" in row and "fair 33.5c \u00b15c" in row and "our orders: bid 28c" in row
    assert "last: reprice (quote)" in row and "ago" not in row  # the snapshot age is in the header only
    bare = next(x for x in lines if x.strip().startswith("99999999"))
    assert "fair" not in bare and "last:" not in bare  # nothing invented


def test_status_human_colour_only_when_asked() -> None:
    from datetime import UTC, datetime

    at = datetime(2026, 12, 6, 3, 0, 0, tzinfo=UTC)
    assert "\x1b[31m" in kit.human_status(at, {"trading_state": "HALTED"}, at, color=True)
    assert "\x1b" not in kit.human_status(at, {"trading_state": "HALTED"}, at, color=False)


def test_status_human_safety_stops_never_says_none_when_not_active() -> None:
    from datetime import UTC, datetime

    at = datetime(2026, 12, 6, 3, 0, 0, tzinfo=UTC)
    assert "safety stops: see state" in kit.human_status(at, {"trading_state": "HALTED"}, at)
    assert "safety stops: see state, breaker trips 0" in kit.human_status(
        at, {"trading_state": "HALTED", "breaker_trips": 0}, at)
    assert "safety stops: none" in kit.human_status(at, {"trading_state": "ACTIVE"}, at)
    assert "safety stops: cause daily_loss" in kit.human_status(at, {"trading_state": "HALTED", "cause": "daily_loss"}, at)
