"""R44: append-only SQLite Store."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import REPO_ROOT

from mercatrix.store import SqliteStore, StoreEvent

T0 = datetime(2026, 12, 5, 7, 0, tzinfo=UTC)


def ev(i: int, kind: str = "status") -> StoreEvent:
    return StoreEvent(kind=kind, at=T0 + timedelta(seconds=i), data={"i": i})  # type: ignore[arg-type]


def test_store_append_only(tmp_path: Path) -> None:
    db = tmp_path / "s.db"
    s = SqliteStore(str(db))
    s.append(ev(1))
    # no update or delete method on the Store
    public = {n for n in dir(s) if not n.startswith("_")}
    assert not any(w in n for n in public for w in ("update", "delete", "remove", "clear", "truncate", "drop"))
    # a raw connection cannot UPDATE or DELETE: the triggers raise
    con = sqlite3.connect(db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE events SET data = '{}'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM events")
    con.close()
    assert [e.data for e in s.events("status")] == [{"i": 1}]


def test_store_settings(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "s.db"))
    assert s._pragma("journal_mode") == "wal"
    assert s._pragma("synchronous") == 2  # FULL
    assert s._pragma("busy_timeout") == 5000


def test_store_round_trip_and_since(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "s.db"))
    s.append(ev(1))
    s.append(ev(2, "fill"))
    s.append(ev(3))
    got = list(s.events("status"))
    assert [e.data["i"] for e in got] == [1, 3]
    assert got[0].at == T0 + timedelta(seconds=1)
    assert got[0].at.tzinfo is not None
    assert [e.data["i"] for e in s.events("status", since=T0 + timedelta(seconds=2))] == [3]
    # a second Store on the same file sees the same events (durable before return)
    assert [e.data["i"] for e in SqliteStore(str(tmp_path / "s.db")).events("fill")] == [2]
    with pytest.raises(ValueError):
        s.append(StoreEvent(kind="status", at=datetime(2026, 12, 5), data={}))  # naive time
    with pytest.raises(ValueError):
        s.append(StoreEvent(kind="nope", at=T0, data={}))  # type: ignore[arg-type]


def test_append_many_all_or_none(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "s.db"))
    s.append(ev(0))
    bad = StoreEvent(kind="status", at=T0, data={"x": object()})
    with pytest.raises(TypeError):
        s.append_many([ev(1), ev(2), bad, ev(3)])
    assert [e.data["i"] for e in s.events("status")] == [0]
    s.append_many([ev(1), ev(2, "request_applied")])
    assert [e.data["i"] for e in s.events("status")] == [0, 1]
    assert [e.data["i"] for e in s.events("request_applied")] == [2]


WRITER = """
import sys, time
from datetime import UTC, datetime
from mercatrix.store import SqliteStore, StoreEvent
path, who, n, start = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
s = SqliteStore(path)
while time.time() < start:
    pass
for i in range(n):
    if i % 10 == 0:
        s.append_many([StoreEvent("status", datetime.now(UTC), {"who": who, "i": i, "j": j}) for j in range(3)])
    else:
        s.append(StoreEvent("status", datetime.now(UTC), {"who": who, "i": i}))
"""


def test_store_two_writers(tmp_path: Path) -> None:
    db = tmp_path / "s.db"
    SqliteStore(str(db))  # create schema first
    n = 300
    start = time.time() + 1.0
    env = {"PYTHONPATH": str(REPO_ROOT / "src"), "PATH": "/usr/bin:/bin"}
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", WRITER, str(db), who, str(n), str(start)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for who in ("agent", "web")
    ]
    for p in procs:
        _out, err = p.communicate(timeout=50)
        assert p.returncode == 0, err
        assert "database is locked" not in err
    rows = list(SqliteStore(str(db)).events("status"))
    per_writer = n - n // 10 + (n // 10) * 3
    assert len(rows) == 2 * per_writer
    assert {r.data["who"] for r in rows} == {"agent", "web"}


class _CommitFailsOnce:
    """Wraps a sqlite3 connection; the first COMMIT raises (as a full disk or I/O error would)."""

    def __init__(self, con: sqlite3.Connection) -> None:
        self._con = con
        self.failed = False

    def cursor(self) -> object:
        outer = self
        real = self._con.cursor()

        class Cur:
            def execute(self, sql: str, *a: object) -> object:
                if sql == "COMMIT" and not outer.failed:
                    outer.failed = True
                    raise sqlite3.OperationalError("disk I/O error (test)")
                return real.execute(sql, *a)

        return Cur()

    def __getattr__(self, name: str) -> object:
        return getattr(self._con, name)


def test_store_commit_failure_rolls_back(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "s.db"))
    s.append(ev(0))
    s._con = _CommitFailsOnce(s._con)  # type: ignore[assignment]
    with pytest.raises(sqlite3.OperationalError):
        s.append_many([ev(1), ev(2)])
    s.append(ev(3))  # no "cannot start a transaction within a transaction"
    assert [e.data["i"] for e in SqliteStore(str(tmp_path / "s.db")).events("status")] == [0, 3]


def test_store_events_carry_seq(tmp_path: Path) -> None:
    """R104 (Q-04a-1 B): events() fills StoreEvent.seq from the row id; seq orders events across kinds."""
    s = SqliteStore(str(tmp_path / "s.db"))
    late = datetime(2026, 12, 5, 12, 0, 5, tzinfo=UTC)
    early = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
    s.append(StoreEvent("stop_request", late, {"request_id": "a"}))
    s.append_many([StoreEvent("rearm_request", early, {"request_id": "b"}), StoreEvent("fill", early, {})])
    (stop,) = s.events("stop_request")
    (rearm,) = s.events("rearm_request")
    assert stop.seq is not None and rearm.seq is not None and stop.seq < rearm.seq
    assert StoreEvent("fill", early, {}).seq is None  # a new event has no seq until it is read back
