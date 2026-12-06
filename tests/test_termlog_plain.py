"""Ticket 37: the terminal log in plain words, one line per market per tick. Records are not touched."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from test_followups_09 import _agent, _hold, _quote_decision, _SpyEx
from test_tick import NOW, _records

from mercatrix.termlog import TermPrinter, format_line, plain_words

M = "0.0.12345678"


@pytest.mark.parametrize(("raw", "plain"), [
    ("F 38.9c u 4.8c delta 5.2c; bid 30c", "fair 38.9c ±4.8c, buffer 5.2c; bid 30c"),
    ("F 40c: no quote side inside the tick band", "fair 40c: no quote side inside the tick band"),
    ("F 38.9c -> 41.0c; bid 30c -> 32c", "fair 38.9c -> 41.0c; bid 30c -> 32c"),
    ("no reference price_model:SAUCE:SAUCE-USD@saucerswap here", "no reference SAUCE price model here"),
    ("price_model:HBAR", "HBAR price model"),
    ("F 33c; not sent: leg_rejected", "fair 33c; not sent: Prism rejected the order"),
    ("not sent: leg_unknown", "not sent: Prism's answer to the order is not known"),
    ("plain text stays", "plain text stays"),
])
def test_plain_words_mapping(raw: str, plain: str) -> None:
    assert plain_words(raw) == plain


def test_a_hold_line_uses_plain_words() -> None:
    rec = {"k": "hold", "m": M, "t": "2026-12-05T03:26:00Z", "code": "leg_rejected",
           "why": "F 33c u 4c delta 2c; bid 30c; not sent: leg_rejected"}
    line = format_line(rec, None, True)
    assert "fair 33c ±4c, buffer 2c" in line and "Prism rejected the order" in line
    assert "leg_rejected" not in line and " u 4c" not in line


def _p(out: io.StringIO) -> TermPrinter:
    return TermPrinter(out, True, False)


def _raw(**kw: object) -> bytes:
    return json.dumps({"m": M, "t": "2026-12-05T03:26:00Z", **kw}).encode()


def test_one_line_per_market_per_tick_with_short_tags() -> None:
    out = io.StringIO()
    p = _p(out)
    p.begin_tick()
    p(_raw(k="hold", code="would_cross"), None)
    p(_raw(k="hold", code="leg_rejected"), None)
    p(_raw(k="quote", b=30, a=40), None)
    p(_raw(k="hold", m="0.0.99999999", code="resting"), None)
    assert out.getvalue() == ""  # nothing until the tick ends
    p.end_tick()
    lines = out.getvalue().splitlines()
    assert len(lines) == 2
    assert "QUOTE" in lines[0] and "12345678" in lines[0]
    assert lines[0].endswith("(earlier this tick: it would cross a resting order, Prism rejected the order)")
    assert "HOLD" in lines[1] and "earlier" not in lines[1]


def test_outside_a_tick_each_record_prints_at_once() -> None:
    out = io.StringIO()
    _p(out)(_raw(k="hold", code="would_cross"), None)
    assert out.getvalue().count("\n") == 1


def test_the_place_rejected_and_halted_lines_are_kept() -> None:
    line = "place REJECTED 12345678 BUY_YES 33c: http=200 grpc-status=7 grpc-message=not available in your region"
    out = io.StringIO()
    p = _p(out)
    p.note(line)
    p.note("HALTED: Prism refused 3 orders in a row because it is not available in this region")
    assert out.getvalue().splitlines()[0] == line and "HALTED:" in out.getvalue()


def _recs(tmp: Path, printer: object) -> list[object]:
    tmp.mkdir(exist_ok=True)
    with pytest.MonkeyPatch.context() as mp:
        ag = _agent(tmp, mp, [_quote_decision(), _hold("would_cross")], _SpyEx())
        ag.line_printer = printer
        ag.tick(NOW)
        ag.tick(NOW)
    return [{k: v for k, v in r.items() if k not in ("ri", "id", "run", "t")} for r in _records(tmp)]


def test_records_are_unchanged_by_the_readability_layer(tmp_path: Path, no_network: None) -> None:
    out = io.StringIO()
    with_layer = _recs(tmp_path / "a", _p(out))
    without = _recs(tmp_path / "b", None)
    assert with_layer == without  # the records the log (HCS or JSONL) gets are the same bytes in content
    assert out.getvalue().count("\n") >= 1 and "leg_rejected" not in out.getvalue()
    raw = (tmp_path / "a" / "r.jsonl").read_text()
    assert "fair " not in raw.replace('"f"', "")  # no plain-word text went into the record


def test_fair_shows_once_in_a_line() -> None:
    rec = {"k": "hold", "m": M, "t": "2026-12-05T03:26:00Z", "f": 33, "u": 4, "code": "leg_rejected",
           "why": "F 33c; not sent: leg_rejected"}
    line = format_line(rec, None, True)
    assert line.count("fair 33c") == 1 and "not sent: Prism rejected the order" in line
    rec2 = {**rec, "code": "x", "why": "F 33c u 4c delta 2c; bid 30c"}
    line2 = format_line(rec2, None, True)
    assert line2.count("fair") == 1 and "fair 33c ±4c" in line2 and "buffer 2c; bid 30c" in line2
    rec3 = {**rec, "why": "F 31c; other"}  # a different fair price is information: kept
    assert "fair 31c; other" in format_line(rec3, None, True)
    rec4 = {k: v for k, v in rec.items() if k != "f"}  # no own fair part: the reason keeps its own
    assert format_line(rec4, None, True).count("fair 33c") == 1


def test_every_code_the_code_sets_has_plain_words() -> None:
    from mercatrix.termlog import _TAG_WORDS, _tag

    codes = ["resting", "repricing", "cancel_pending", "no_fair_price", "no_usable_reference", "venue_seed",
             "take_path_off", "check_mapping", "bad_tick", "fed_side_unproven", "live_order_cancel", "resume_wait",
             "stale_resume_wait", "stale_reference", "stale_after_review", "book_unavailable", "record_error",
             "halted", "reduce_only", "take_limit", "capital_cap", "veto_hold", "first_seen", "not_proven",
             "would_cross", "outside_tick_band", "leg_rejected", "non_positive_size"]
    for c in codes:
        assert "_" not in _tag({"k": "hold", "code": c}), c
    assert _TAG_WORDS["resting"] == "our quote still rests"
    assert _tag({"k": "hold", "code": "something_new"}) == "something new"  # an unknown code stays readable
