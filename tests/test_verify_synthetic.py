"""Gate 12 F3: the verify driver's stand-in records can never reach a real log, a LIVE read, or product code."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

from mercatrix import hcslog
from mercatrix.policy import load_policy
from mercatrix.web import make_app

DRIVE = REPO_ROOT / ".claude" / "skills" / "verify" / "drive.py"
STAND_IN = "[verify stand-in]"


@pytest.fixture(scope="module")
def drive():
    spec = importlib.util.spec_from_file_location("verify_drive", DRIVE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["verify_drive"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def synthetic_log(drive, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    def never(*_a: object, **_k: object) -> None:
        raise AssertionError("HcsLog.submit was called: a stand-in record would reach Hedera")

    monkeypatch.setattr(hcslog.HcsLog, "submit", never)
    jsonl, store = tmp_path / "r.jsonl", tmp_path / "s.db"
    drive.run_agent(jsonl, store, 1)
    drive.add_synthetic(jsonl, store)
    return jsonl, store


def test_synthetic_only_in_tmp_paper_files_and_no_topic(drive, synthetic_log: tuple[Path, Path], tmp_path: Path) -> None:
    jsonl, store = synthetic_log
    assert jsonl.parent == tmp_path and store.parent == tmp_path
    rt = drive.runtime(jsonl, store)
    assert rt.hcs_topic_id is None
    assert rt.mode == "PAPER"
    assert drive.HBAR in jsonl.read_text()  # written by the PAPER log writer; HcsLog.submit never ran (it raises)


def test_every_synthetic_record_says_so(drive, synthetic_log: tuple[Path, Path]) -> None:
    jsonl, _ = synthetic_log
    from mercatrix.records import decode

    recs = [decode(raw).fields for _, raw in hcslog.read_paper_log(str(jsonl))]
    synthetic = [r for r in recs if r.get("m") == drive.HBAR or str(r.get("why", "")).startswith(STAND_IN)]
    assert synthetic, "no synthetic record found"
    marked = [r for r in recs if str(r.get("why", "")).startswith(STAND_IN)]
    assert len(marked) >= 7, "each stand-in record carries the prefix"
    assert all(str(r["why"]).startswith(STAND_IN) for r in synthetic)


def test_live_records_404_on_a_synthetic_log_and_paper_shows_it(drive, synthetic_log: tuple[Path, Path]) -> None:
    jsonl, _ = synthetic_log
    live, _ = load_policy(str(REPO_ROOT / "policy" / "policy.live.toml"))
    assert TestClient(make_app(live, str(jsonl))).get("/records").status_code == 404
    paper, _ = load_policy(str(REPO_ROOT / "policy" / "policy.paper.toml"))
    body = TestClient(make_app(paper, str(jsonl))).get("/records")
    assert body.status_code == 200
    assert drive.HBAR in body.text


def test_product_code_never_names_the_stand_ins(drive) -> None:
    banned = ("add_synthetic", "fresh_status", "hbar-synthetic", "SYNTH")
    for root in (REPO_ROOT / "src", REPO_ROOT / "dashboard" / "js"):
        for f in root.rglob("*"):
            if f.suffix in {".py", ".mjs", ".js"}:
                text = f.read_text()
                for word in banned:
                    assert word not in text, f"{word} found in {f.relative_to(REPO_ROOT)}"
