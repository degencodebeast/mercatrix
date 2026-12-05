"""R103: GET /records serves the PAPER JSONL records in PAPER mode only; LIVE gives 404."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from conftest import LIVE_POLICY, PAPER_POLICY
from fastapi.testclient import TestClient

from mercatrix.hcslog import JsonlLog
from mercatrix.policy import load_policy
from mercatrix.web import get_records, make_app


def _log_two(path: Path) -> list[bytes]:
    recs = [b'{"k":"config","ph":"' + b"a" * 64 + b'","ri":"2cf85d99","v":1}',
            b'{"k":"hold","m":"m1","ri":"2cf85d99","v":1}']
    log = JsonlLog(str(path), "uaid:paper:test")
    for r in recs:
        log.submit(r, 1.0)
    return recs


def _want(recs: list[bytes]) -> list[dict[str, object]]:
    return [{"seq": 1, "rec": json.loads(recs[0])}, {"seq": 2, "rec": json.loads(recs[1])}]


def test_get_records_paper_only(tmp_path: Path, no_network: None) -> None:
    path = tmp_path / "r.jsonl"
    recs = _log_two(path)
    paper, _ = load_policy(str(PAPER_POLICY))
    live, _ = load_policy(str(LIVE_POLICY))
    assert get_records(paper, str(path)) == _want(recs)
    assert get_records(live, str(path)) is None


def test_records_route_paper_only(tmp_path: Path) -> None:
    """No no_network fixture here: the ASGI test client needs a local socketpair (asyncio self-pipe)."""
    path = tmp_path / "r.jsonl"
    recs = _log_two(path)
    paper, _ = load_policy(str(PAPER_POLICY))
    live, _ = load_policy(str(LIVE_POLICY))
    assert paper.mode == "PAPER" and live.mode == "LIVE"
    want = _want(recs)

    r = TestClient(make_app(paper, str(path))).get("/records")
    assert r.status_code == 200
    assert r.json() == want
    assert TestClient(make_app(live, str(path))).get("/records").status_code == 404
    # a LIVE policy never reads the file, even when one is there
    assert TestClient(make_app(dataclasses.replace(paper, mode="LIVE"), str(path))).get("/records").status_code == 404


def test_records_route_empty_log(tmp_path: Path) -> None:
    paper, _ = load_policy(str(PAPER_POLICY))
    r = TestClient(make_app(paper, str(tmp_path / "none.jsonl"))).get("/records")
    assert (r.status_code, r.json()) == (200, [])
