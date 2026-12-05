"""R51, R116: obligation metrics (uptime, spread, depth) computed from the records alone."""

from __future__ import annotations

import base64
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY, REPO_ROOT

from mercatrix import metrics
from mercatrix.domain import (
    Decision,
    DecisionKind,
    MarketId,
    Micros,
    QuotePair,
    StateChange,
    TradingState,
    Usd,
)
from mercatrix.hcslog import JsonlLog
from mercatrix.records import DecisionRecord, decode, encode

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
WINDOW = (T0, T0 + timedelta(minutes=10))
UAID = "uaid:paper:x"
HASH = "ab" * 32


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _dec(kind: DecisionKind, m: str, bid: int | None = None, ask: int | None = None, size: float = 1.0,
         phase: str | None = None) -> Decision:
    q = QuotePair(Micros(bid) if bid is not None else None, Micros(ask) if ask is not None else None, Usd(size)) \
        if (bid is not None or ask is not None) else None
    return Decision(MarketId(m), kind, "c", "w", None, None, None, None, None, q, None,
                    reprice_id=None, reprice_phase=phase)  # type: ignore[arg-type]


def _rec(d: Decision | StateChange, minutes: float) -> bytes:
    return encode(d, HASH, UAID, {"t": _at(minutes)})


def _records(raws: list[bytes]) -> list[DecisionRecord]:
    return [decode(r) for r in raws]


def _script() -> list[bytes]:
    return [
        _rec(_dec(DecisionKind.QUOTE, "m1", 400_000, 460_000, 1.0), 0),                # up, spread 6c, depth 1
        _rec(_dec(DecisionKind.REPRICE, "m1", None, None, phase="cancel"), 4),         # down
        _rec(_dec(DecisionKind.REPRICE, "m1", 420_000, 460_000, 2.0, phase="place"), 5),  # up, spread 4c, depth 2
        _rec(_dec(DecisionKind.PULL, "m1"), 8),                                        # down
        _rec(_dec(DecisionKind.HOLD, "m2"), 1),                                        # m2 never quotes
    ]


def test_metrics_from_records() -> None:
    by = {o.market: o for o in metrics.compute(_records(_script()), WINDOW)}
    assert sorted(by) == ["m1", "m2"]
    m1 = by[MarketId("m1")]
    assert m1.two_sided_uptime_pct == pytest.approx(70.0)  # (4 + 3) of 10 minutes
    assert m1.avg_spread_c == pytest.approx((4 * 6 + 3 * 4) / 7)  # time-weighted over the quoted time
    assert m1.quoted_depth_usd == pytest.approx((4 * 1.0 + 3 * 2.0) / 7)
    m2 = by[MarketId("m2")]
    assert (m2.two_sided_uptime_pct, m2.avg_spread_c, m2.quoted_depth_usd) == (0.0, 0.0, 0.0)


def test_metrics_one_sided_halt_and_restart_end_uptime() -> None:
    raws = [
        _rec(_dec(DecisionKind.QUOTE, "m1", 400_000, 460_000), 0),
        _rec(_dec(DecisionKind.QUOTE, "m1", 400_000, None), 2),  # one-sided: not two-sided uptime
        _rec(_dec(DecisionKind.QUOTE, "m1", 400_000, 460_000), 3),
        _rec(StateChange(TradingState.ACTIVE, TradingState.HALTED, "operator_stop", "operator-cli",
                         "stop", _at(5)), 5),  # account-wide: every market off
        _rec(_dec(DecisionKind.HOLD, "m1"), 6),  # a Hold does not turn quotes back on
    ]
    (m1,) = metrics.compute(_records(raws), WINDOW)
    assert m1.two_sided_uptime_pct == pytest.approx(40.0)  # 0-2 and 3-5
    cfg = [*raws[:1], encode_config(4)]
    (m1b,) = metrics.compute(_records(cfg), WINDOW)  # a new run's `config`: startup cancel-all ends the quotes
    assert m1b.two_sided_uptime_pct == pytest.approx(40.0)


def encode_config(minutes: float) -> bytes:
    from mercatrix.policy import load_policy
    from mercatrix.records import ConfigRecord, config_summary

    p, h = load_policy(str(PAPER_POLICY))
    return encode(ConfigRecord(h, "01934f5e-7b3c-7abc-8def-0123456789ab", config_summary(p)), h, UAID,
                  {"t": _at(minutes)})


def test_metrics_empty() -> None:
    assert metrics.compute([], WINDOW) == []


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "mercatrix.metrics", *args],  # noqa: S603 - fixed argv
                          capture_output=True, text=True, cwd=REPO_ROOT, check=True,
                          env={"PYTHONPATH": str(REPO_ROOT / "src"), "PATH": ""})


def test_metrics_cli_jsonl(tmp_path: Path) -> None:
    path = str(tmp_path / "r.jsonl")
    log = JsonlLog(path, UAID)
    for raw in _script():
        log.submit(raw, 1.0)
    out = _run_cli("--jsonl", path, "--from", WINDOW[0].isoformat(), "--to", WINDOW[1].isoformat()).stdout
    rows = [line.split() for line in out.strip().splitlines()]
    assert rows[0] == ["market", "uptime_pct", "avg_spread_c", "depth_usd"]
    by = {r[0]: r[1:] for r in rows[1:]}
    assert by["m1"] == ["70.0", "5.14", "1.43"]
    assert by["m2"] == ["0.0", "0.00", "0.00"]
    # no window flags: first to last record time
    assert _run_cli("--jsonl", path).stdout.splitlines()[0].split()[0] == "market"


def test_metrics_cli_topic_from_mirror_node() -> None:
    raws = _script()

    def mirror(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/v1/topics/0.0.7001/messages"
        rows = [{"sequence_number": i + 1, "message": base64.b64encode(r).decode()} for i, r in enumerate(raws)]
        return httpx.Response(200, json={"messages": rows, "links": {"next": None}})

    got = metrics.fetch_topic_records("0.0.7001", "https://mirror.invalid", transport=httpx.MockTransport(mirror))
    assert [r.fields["k"] for r in got] == [decode(r).fields["k"] for r in raws]
    by = {o.market: o for o in metrics.compute(got, WINDOW)}
    assert by[MarketId("m1")].two_sided_uptime_pct == pytest.approx(70.0)
