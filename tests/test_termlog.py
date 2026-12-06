"""Ticket 27: one plain terminal line per written record; the print can never change a tick."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from test_followups_09 import _agent, _hold, _quote_decision, _SpyEx
from test_tick import NOW, _records

from mercatrix.termlog import TermPrinter, color_enabled, format_line

M = "0.0.12345678"


@pytest.mark.parametrize(("rec", "seq", "paper", "line"), [
    ({"k": "quote", "m": M, "t": "2026-12-05T03:23:48Z", "f": 33, "u": 5, "b": 28, "a": 34}, 216, False,
     "03:23:48  QUOTE  12345678  bid 28c  ask 34c  fair 33c ±5c  HCS #216"),
    ({"k": "reprice", "m": M, "t": "2026-12-05T03:24:00Z", "f": 33, "u": 5, "b": 28, "a": 34, "d": 2, "rph": "place"}, 7,
     False, "03:24:00  REPRICE  12345678  bid 28c  ask 34c  fair 33c ±5c  gap 2c  HCS #7"),
    ({"k": "reprice", "m": M, "t": "2026-12-05T03:24:10Z", "rph": "cancel", "why": "cancelled bid 5.5c"}, None, True,
     "03:24:10  REPRICE  12345678  cancelled our quote to move it  PAPER"),
    ({"k": "take", "m": M, "t": "2026-12-05T03:25:00Z", "f": 40, "u": 3, "tk": {"p": 36}}, 9, False,
     "03:25:00  TAKE  12345678  fair 40c ±3c  took a stale order at 36c  HCS #9"),
    ({"k": "hold", "m": M, "t": "2026-12-05T03:26:00Z", "f": 31, "code": "would_cross"}, None, True,
     ("03:26:00  HOLD  12345678  fair 31c  Our price would cross an order that already rests on the venue. "
      "We hold it back and send no order.  PAPER")),
    ({"k": "refuse", "m": M, "t": "2026-12-05T03:27:00Z", "mc": "different_event"}, 3, False,
     "03:27:00  REFUSE  12345678  rules do not settle on the same event (different_event)  HCS #3"),
    ({"k": "pull", "m": M, "t": "2026-12-05T03:28:00Z", "why": "daily loss stop"}, None, True,
     "03:28:00  PULL  12345678  daily loss stop  PAPER"),
])
def test_one_line_per_record_kind(rec: dict[str, Any], seq: int | None, paper: bool, line: str) -> None:
    assert format_line(rec, seq, paper) == line


def test_missing_fields_are_left_out_never_invented() -> None:
    assert format_line({"k": "hold"}, None, True) == "HOLD  PAPER"
    assert format_line({"k": "quote", "m": M, "b": 28}, 5, False) == "QUOTE  12345678  bid 28c  HCS #5"


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_no_tty_no_ansi() -> None:
    out = io.StringIO()
    assert color_enabled(out, {}) is False
    TermPrinter(out, True, color_enabled(out, {}))(b'{"k":"quote","m":"m1","b":28}', 0)
    assert "\x1b" not in out.getvalue()


def test_tty_gives_colour_and_no_color_turns_it_off() -> None:
    tty = _Tty()
    assert color_enabled(tty, {}) is True
    assert color_enabled(tty, {"NO_COLOR": "1"}) is False
    TermPrinter(tty, True, color_enabled(tty, {"NO_COLOR": "1"}))(b'{"k":"quote","m":"m1","b":28}', 0)
    assert "\x1b" not in tty.getvalue()
    assert "\x1b[32mQUOTE\x1b[0m" in format_line({"k": "quote"}, None, True, color=True)


def _run(tmp_path: Path, printer: Any) -> tuple[list[Any], list[dict[str, Any]], Any]:
    tmp_path.mkdir(exist_ok=True)
    with pytest.MonkeyPatch.context() as mp:  # a fresh patch per run: two runs in one test
        ag = _agent(tmp_path, mp, [_quote_decision(), _hold("would_cross")], _SpyEx())
        ag.line_printer = printer
        out = [ag.tick(NOW), ag.tick(NOW)]
    # `t` is left out too: the config record is stamped by the real clock inside records.encode, so two runs that
    # straddle a second boundary differ in `t` alone (the cause of a flake in full runs). Every other field is compared.
    recs = [{k: v for k, v in r.items() if k not in ("ri", "id", "run", "t")} for r in _records(tmp_path)]
    return out, recs, ag


def test_two_runs_compare_equal_even_when_the_clock_moves_between_them(tmp_path: Path, no_network: None,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression for the flake: a clock that gives a different second to every record stamp changes no compared field."""
    from datetime import UTC, datetime, timedelta

    import mercatrix.records as records_mod

    n = [0]

    class Moving(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            n[0] += 1
            return cls(2026, 12, 6, 3, 0, 0, tzinfo=UTC) + timedelta(seconds=n[0])

    monkeypatch.setattr(records_mod, "datetime", Moving)
    out_a, recs_a, _ = _run(tmp_path / "a", None)
    out_b, recs_b, _ = _run(tmp_path / "b", None)
    assert n[0] > 0  # the stamps did come from the moving clock
    assert out_a == out_b and recs_a == recs_b


def test_agent_prints_one_line_per_written_record(tmp_path: Path, no_network: None) -> None:
    got: list[tuple[bytes, int]] = []
    _, recs, _ = _run(tmp_path, lambda raw, seq: got.append((raw, seq)))
    decisions = [r for r in recs if r["k"] in ("quote", "reprice", "hold", "refuse", "pull", "take")]
    assert len(got) == len(decisions) > 0  # the startup config record is not a tick decision
    assert [seq for _, seq in got] == sorted(seq for _, seq in got)


def test_raising_printer_leaves_the_decisions_identical(tmp_path: Path, no_network: None) -> None:
    base_out, base_recs, _ = _run(tmp_path / "a", None)

    def boom(raw: bytes, seq: int) -> None:
        raise RuntimeError("printer broke")

    out, recs, _ = _run(tmp_path / "b", boom)
    assert out == base_out
    assert recs == base_recs


def test_closed_stdout_does_not_stop_the_agent(tmp_path: Path, no_network: None, caplog: pytest.LogCaptureFixture) -> None:
    base_out, base_recs, _ = _run(tmp_path / "a", None)

    class Broken(io.StringIO):
        def write(self, s: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

    calls: list[int] = []
    inner = TermPrinter(Broken(), True, False)

    def printer(raw: bytes, seq: int) -> None:
        calls.append(seq)
        inner(raw, seq)

    out, recs, ag = _run(tmp_path / "b", printer)
    assert out == base_out and recs == base_recs
    assert len(calls) == 1 and ag.line_printer is None  # one try, one warning, then it stops
    assert sum("terminal line not printed" in r.message for r in caplog.records) == 1
    closed = io.StringIO()
    closed.close()
    with pytest.raises(ValueError):
        TermPrinter(closed, True, False)(b'{"k":"hold"}', 0)  # the agent guard catches this one


def _count_last_sequence(tmp_path: Path, printer: Any) -> tuple[int, list[int], list[Any]]:
    from datetime import timedelta

    tmp_path.mkdir(exist_ok=True)
    got: list[int] = []
    with pytest.MonkeyPatch.context() as mp:
        ag = _agent(tmp_path, mp, [_hold("would_cross")], _SpyEx())
        ag.log._gate._every = timedelta(hours=1)  # type: ignore[attr-defined]  # the R50 Hold filter on
        calls: list[int] = []
        real = ag.log.last_sequence

        def counted() -> int | None:
            calls.append(1)
            return real()

        ag.log.last_sequence = counted  # type: ignore[method-assign]
        ag.line_printer = printer(got) if printer else None
        out = [ag.tick(NOW), ag.tick(NOW)]  # the second Hold is filtered: SUCCESS, same sequence
    return len(calls), got, out


def test_print_makes_no_extra_log_call_and_filtered_hold_prints_nothing(tmp_path: Path, no_network: None) -> None:
    """The print path reads only the receipt: the same `last_sequence` calls as with no printer (LIVE reads the
    mirror when it is unset), the same decisions, and the filtered Hold prints nothing."""
    base_calls, _, base_out = _count_last_sequence(tmp_path / "a", None)
    calls, got, out = _count_last_sequence(tmp_path / "b", lambda got: lambda raw, seq: got.append(seq))
    assert calls == base_calls
    assert out == base_out
    assert len(got) == 1


@pytest.mark.parametrize("make", ["hcs", "jsonl"])
def test_filtered_hold_returns_success_with_the_last_written_sequence(make: str, tmp_path: Path) -> None:
    """Pins what the print guard relies on: a Hold the R50 filter drops returns SUCCESS and the sequence of the last
    written record, so the guard (same sequence as the last print) prints nothing."""
    from datetime import UTC, datetime, timedelta

    from test_hcslog import TOPIC, UAID, _hold

    from mercatrix.hcslog import HcsLog, JsonlLog
    from mercatrix.venue.fake import FakeChain

    every = timedelta(minutes=15)
    log = (HcsLog(TOPIC, FakeChain(), UAID, hold_every=every) if make == "hcs"
           else JsonlLog(str(tmp_path / "j.jsonl"), UAID, hold_every=every))
    t0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
    first = log.submit(_hold("a", 0.410, t0), 1.0)
    skipped = log.submit(_hold("a", 0.411, t0 + timedelta(seconds=10)), 1.0)
    assert (first.status, first.sequence) == ("SUCCESS", 1)
    assert (skipped.status, skipped.sequence) == ("SUCCESS", 1)


def test_success_without_a_sequence_prints_hcs_seq_unknown(tmp_path: Path, no_network: None) -> None:
    """A SUCCESS receipt with sequence None or 0 is a real write: the line says `HCS seq ?`, never a guessed number,
    and the field of the last written sequence is left alone."""
    from mercatrix.hcslog import HcsReceipt

    assert format_line({"k": "quote", "m": M}, None, False) == "QUOTE  12345678  HCS seq ?"
    assert format_line({"k": "quote", "m": M}, None, True) == "QUOTE  12345678  PAPER"
    lines: list[str] = []
    with pytest.MonkeyPatch.context() as mp:
        ag = _agent(tmp_path, mp, [_hold("would_cross")], _SpyEx())
        ag.line_printer = lambda raw, seq: lines.append(format_line(json.loads(raw), seq, False))
    for seq in (0, None):
        ag._emit_line(b'{"k":"quote","m":"m1"}', HcsReceipt(sequence=seq, status="SUCCESS"), 4)  # type: ignore[arg-type]
    ag._emit_line(b'{"k":"quote","m":"m1"}', HcsReceipt(sequence=0, status="UNKNOWN"), 4)
    assert lines == ["QUOTE  m1  HCS seq ?", "QUOTE  m1  HCS seq ?"]
    ag._note_written(HcsReceipt(sequence=0, status="SUCCESS"))
    assert ag._last_written_seq != 0  # an unknown sequence leaves the field alone


def test_dropped_hold_after_a_non_decision_write_prints_no_phantom_line(tmp_path: Path, no_network: None) -> None:
    """rev-27 scenario, real JsonlLog: hold printed #N, a `_submit` record takes #N+1, the identical Hold is dropped and
    returns #N+1. Exactly one hold line prints. (A record without a market leaves the Hold run alone.)"""
    from datetime import timedelta

    from mercatrix.records import IdentityRecord

    tmp_path.mkdir(exist_ok=True)
    got: list[tuple[str, int | None]] = []
    with pytest.MonkeyPatch.context() as mp:
        ag = _agent(tmp_path, mp, [_hold("would_cross")], _SpyEx())
        ag.log._gate._every = timedelta(hours=1)  # type: ignore[attr-defined]
        ag.line_printer = lambda raw, seq: got.append((json.loads(raw)["k"], seq))
        ag.tick(NOW)  # the Hold is written and printed
        ag._submit(IdentityRecord(ag.uaid), {"ri": ag.ri})  # a non-decision record takes the next sequence
        ag.tick(NOW)  # the identical Hold is dropped by R50: SUCCESS with the sequence of that record
    assert [k for k, _ in got] == ["hold"]


def test_stored_text_is_sanitised_before_it_prints() -> None:
    line = format_line({"k": "pull", "m": M, "why": "a\x1b[2J\nFAKE", "mc": "x"}, None, True)
    assert "\x1b" not in line and "\n" not in line
    assert "a [2J FAKE" in line
    refuse = format_line({"k": "refuse", "m": M, "mc": "e\x1b[0m\r\nX"}, 3, False)
    assert "\x1b" not in refuse and "\n" not in refuse and "\r" not in refuse
    assert len(format_line({"k": "hold", "why": "z" * 1000}, None, True)) < 250
