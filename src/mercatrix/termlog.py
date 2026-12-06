"""Ticket 27: one plain terminal line per record the agent writes.

Built only from the record's own fields. A missing field leaves its part out; nothing is invented. The agent calls the
printer after the record is written, inside a guard (see Agent._emit_line), so a print can never change a tick.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from typing import Any, TextIO

from mercatrix.whytext import cents, is_num, kind_word, plain_reason, short_market

_KIND_COLOR = {"quote": "32", "reprice": "36", "take": "35", "hold": "2", "refuse": "33", "pull": "31"}


def color_enabled(stream: TextIO, environ: Mapping[str, str] | None = None) -> bool:
    """Colour only on a terminal, and never when NO_COLOR is set to a non-empty value (no-color.org)."""
    env = os.environ if environ is None else environ
    if env.get("NO_COLOR"):
        return False
    try:
        return bool(stream.isatty())
    except (ValueError, OSError, AttributeError):
        return False


def clean(text: object, limit: int = 160) -> str:
    """Stored text is data: printable characters only (ESC and newlines become spaces), cut short."""
    return "".join(c if c.isprintable() else " " for c in str(text))[:limit]


_REASON_WORDS = {
    "leg_rejected": "Prism rejected the order",
    "leg_unknown": "Prism's answer to the order is not known",
    "leg_error": "an error stopped the second order, so the first was cancelled",
    "book_read_failed": "the order book could not be read",
    "halt_pending": "a halt is pending",
    "ledger_refused": "the order ledger refused it",
    "stop_requested": "a stop was requested",
    "would_cross": "it would cross a resting order",
    "outside_tick_band": "the price is outside the allowed band",
    "off_tick": "the price is not on the price grid",
    "below_min_size": "the order is below the minimum size",
    "no_market_tick": "no price grid is known for the market",
}
_UNTIL = r"[^\s;,)]*"


def plain_words(text: str) -> str:
    """Ticket 37, terminal only: code-made reason text in plain words. The records themselves are not changed."""
    t = re.sub(r"\bF (-?[\d.]+c) u (-?[\d.]+c) delta (-?[\d.]+c)", r"fair \1 ±\2, buffer \3", text)
    t = re.sub(r"\bF (-?[\d.]+c) -> (-?[\d.]+c)", r"fair \1 -> \2", t)
    t = re.sub(r"\bF (-?[\d.]+c)", r"fair \1", t)
    t = re.sub(rf"price_model:(\w+)(?::{_UNTIL})?", r"\1 price model", t)
    for code, words in _REASON_WORDS.items():
        t = re.sub(rf"\b{code}\b", words, t)
    return t


def _tag(rec: Mapping[str, Any]) -> str:
    code = rec.get("code")
    word = _REASON_WORDS.get(str(code)) if code else None
    return word or (str(code).replace("_", " ") if code else str(rec.get("k")))


def _why(rec: Mapping[str, Any]) -> str | None:
    k = rec.get("k")
    if k == "refuse":
        mc = rec.get("mc")
        return f"rules do not settle on the same event ({clean(mc, 40)})" if mc is not None else "rules do not settle on the same event"
    if k == "reprice" and (rec.get("rph") == "cancel" or str(rec.get("why") or "").startswith("cancelled ")):
        return "cancelled our quote to move it"
    if k == "take":
        tk = rec.get("tk")
        if isinstance(tk, Mapping) and is_num(tk.get("p")):
            return f"took a stale order at {cents(tk['p'])}"
        return "took a stale order"
    if k in ("hold", "pull"):
        text = plain_reason(rec) or rec.get("why")
        return clean(plain_words(str(text))) if text else None
    return None


def format_line(rec: Mapping[str, Any], seq: int | None, paper: bool, color: bool = False) -> str:
    """One line for one decision record. `seq` is the HCS sequence (LIVE); `paper` marks a PAPER record."""
    parts: list[str] = []
    t = rec.get("t")
    if isinstance(t, str) and len(t) >= 19:
        parts.append(t[11:19])
    word = kind_word(rec.get("k"))
    parts.append(f"\x1b[{_KIND_COLOR[rec['k']]}m{word}\x1b[0m" if color and rec.get("k") in _KIND_COLOR else word)
    if rec.get("m") is not None:
        parts.append(clean(short_market(rec["m"]), 8))
    for key, label in (("b", "bid"), ("a", "ask")):
        if is_num(rec.get(key)):
            parts.append(f"{label} {cents(rec[key])}")
    if is_num(rec.get("f")):
        parts.append(f"fair {cents(rec['f'])}" + (f" ±{cents(rec['u'])}" if is_num(rec.get("u")) else ""))
    if is_num(rec.get("d")):
        parts.append(f"gap {cents(rec['d'])}")
    why = _why(rec)
    if why:
        parts.append(why)
    if paper:
        parts.append("PAPER")
    else:
        parts.append(f"HCS #{seq}" if seq else "HCS seq ?")  # a real write whose sequence is unknown: say so
    return "  ".join(parts)


class TermPrinter:
    """Prints `format_line` to a stream. It raises on a broken stream; the agent's guard catches that."""

    def __init__(self, stream: TextIO, paper: bool, color: bool) -> None:
        self.stream = stream
        self.paper = paper
        self.color = color
        self._group: dict[str, list[tuple[Mapping[str, Any], str]]] | None = None  # market -> (record, line), in a tick

    def __call__(self, raw: bytes, sequence: int | None) -> None:
        rec = json.loads(raw)
        line = format_line(rec, sequence, self.paper, self.color)
        if self._group is not None and rec.get("m") is not None:
            self._group.setdefault(str(rec["m"]), []).append((rec, line))  # one line per market per tick (end_tick)
            return
        self.stream.write(line + "\n")
        self.stream.flush()

    def begin_tick(self) -> None:
        self._group = {}

    def end_tick(self) -> None:
        """One line per market: the last record in full; earlier records of that market as short tags."""
        group, self._group = self._group, None
        for items in (group or {}).values():
            line = items[-1][1]
            if len(items) > 1:
                line += "  (earlier this tick: " + ", ".join(_tag(r) for r, _ in items[:-1]) + ")"
            self.stream.write(line + "\n")
        self.stream.flush()

    def note(self, text: str) -> None:
        """One plain line that is not a record (ticket 35: a REJECTED place). Printable characters only."""
        self.stream.write(clean(text, 400) + "\n")
        self.stream.flush()
