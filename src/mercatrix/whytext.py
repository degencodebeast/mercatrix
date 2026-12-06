"""Plain "why" sentence for one decision record. A Python port of `whySentence` in dashboard/js/model.mjs (ticket 25).

Built only from the record's own fields (and the previous priced record of the same market). A shared fixture,
tests/fixtures/why_cases.json, pins the same sentence in a node test and a pytest. Change both sides together.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

Rec = Mapping[str, Any]


def _num_text(v: float) -> str:
    """A number the way JS prints it: 5.0 -> "5"."""
    return str(int(v)) if float(v) == int(v) else str(v)


def is_num(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def cents(x: object) -> str:
    """JS `cents`: `${+Number(x).toFixed(1)}c`, "none" for a missing value. toFixed rounds an exact tie up."""
    if x is None:
        return "none"
    if not is_num(x):
        return "NaNc"
    d = Decimal(float(x)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)  # type: ignore[arg-type]
    return f"{_num_text(float(d))}c"


def short_market(market_id: object) -> str:
    return str(market_id)[-8:]


KIND_WORD = {"quote": "QUOTE", "reprice": "REPRICE", "hold": "HOLD", "refuse": "REFUSE", "pull": "PULL", "take": "TAKE"}


def kind_word(k: object) -> str:
    return KIND_WORD.get(str(k), str(k).upper())


def reason_table(gap: str = "") -> dict[str, str]:
    """Plain words per Hold or Refuse code (the JS `plainReason` table). `gap` is the optional size-times-gap suffix."""
    return {
        "venue_seed": f"A resting order from the venue's own seed account sits far from our fair price. We never take a seed order.{gap}",
        "would_cross": "Our price would cross an order that already rests on the venue. We hold it back and send no order.",
        "outside_tick_band": "Fair price is outside the 5c to 95c band the venue allows, so that side gets no order.",
        "no_fair_price": "No usable reference gives a fair price right now, so we send no quote.",
        "no_usable_reference": "No reference market settles on the same event, so we cannot price this market.",
        "take_path_off": f"A stale order exists, but the Take path is switched off in this build.{gap}",
        "check_mapping": f"The rules of the venue market and its reference may have changed. We re-check them before we act.{gap}",
        "bad_tick": "The price is not on the venue's price grid, so we do not send it.",
        "resume_wait": "A side was cancelled lately. We wait three clean ticks before we quote it again.",
        "fed_side_unproven": "The side of the Fed market is not proven yet, so we do not trade it.",
        "resting": "Our quote still rests at the right price. Nothing to change.",
        "repricing": "A reprice is in progress. We wait for it to end.",
        "cancel_pending": "A cancel is in progress. We wait for it to end.",
        "live_order_cancel": "A live order had no legal price any more, so we cancelled it.",
        "veto_hold": "The AI review stopped this order. The review can stop an order; it never starts one.",
        "first_seen": "We saw this order for the first time. We cannot prove it is stale yet.",
        "not_proven": "We could not prove the order is stale, so we do not take it.",
    }


def plain_reason(rec: Rec) -> str | None:
    code = rec.get("code") or ""
    gap = f" Size times gap: USD {_num_text(rec['sxg']) if is_num(rec['sxg']) else rec['sxg']}." if "sxg" in rec else ""
    return reason_table(gap).get(code)


def _is_cancel(rec: Rec) -> bool:
    why = str(rec.get("why") if rec.get("why") is not None else "")
    return rec.get("rph") == "cancel" or why.startswith("cancelled ")


def _sides_text(rec: Rec) -> str:
    parts = []
    if "b" in rec and rec["b"] is not None:
        parts.append(f"bid {cents(rec['b'])}")
    if "a" in rec and rec["a"] is not None:
        parts.append(f"ask {cents(rec['a'])}")
    return ", ".join(parts) or "no order"


def _reprice_story(rec: Rec, prev: Rec | None) -> str | None:
    if not prev:
        return None
    moves = []
    for key, word in (("b", "bid"), ("a", "ask")):
        if is_num(rec.get(key)) and is_num(prev.get(key)) and rec[key] != prev[key]:
            moves.append({"word": word, "up": rec[key] > prev[key], "from": prev[key], "to": rec[key]})
    if not moves:
        return None

    def verb(m: dict[str, Any]) -> str:
        return "raised" if m["up"] else "lowered"

    clauses = []
    for i, m in enumerate(moves):
        lead = "" if i > 0 and verb(m) == verb(moves[0]) else f"{verb(m)} "
        clauses.append(f"{lead}our {m['word']} from {cents(m['from'])} to {cents(m['to'])}")
    acts = " and ".join(clauses)
    fair_moved = is_num(rec.get("f")) and is_num(prev.get("f")) and rec["f"] != prev["f"]
    if fair_moved:
        out = f"The fair price {'rose' if rec['f'] > prev['f'] else 'fell'} from {cents(prev['f'])} to {cents(rec['f'])}, so we {acts}."
    else:
        out = f"We {acts}."
    missing = [w for k, w in (("b", "bid"), ("a", "ask")) if not is_num(rec.get(k))]
    if len(missing) == 1:
        reason = plain_reason(rec)
        out += f" We did not place the {missing[0]}.{f' {reason}' if reason else ''}"
    return out


def _why_text(rec: Rec) -> str:
    return plain_reason(rec) or str(rec.get("why") if rec.get("why") is not None else "")


def why_sentence(rec: Rec, title: str | None = None, prev: Rec | None = None) -> str:
    """The plain sentence for one record. `title` is the market's short name when known."""
    name = f"“{title}”" if title else f"market {short_market(rec.get('m') or '')}"
    fair = f"fair {cents(rec['f'])} give or take {cents(rec.get('u'))}" if "f" in rec else "no fair price"
    fair = fair[0].upper() + fair[1:]
    k = rec.get("k")
    if k == "quote":
        return f"We quoted {name}: {_sides_text(rec)}. {fair}."
    if k == "reprice":
        if _is_cancel(rec):
            return f"We cancelled our quote on {name} to move it. {fair}."
        story = _reprice_story(rec, prev)
        if story:
            return story
        return f"We moved our quote on {name}: {_sides_text(rec)}. {fair}."
    if k == "take":
        tk = rec.get("tk")
        price = cents(tk.get("p")) if isinstance(tk, Mapping) else "none"
        return f"We took a stale order on {name} at {price}. Fair was {cents(rec.get('f'))}."
    if k == "pull":
        return f"We pulled our orders on {name}. {_why_text(rec)}".strip()
    if k == "refuse":
        mc = rec.get("mc")
        return f"We refused to quote {name}: its rules do not settle on the same event ({mc if mc is not None else 'no class'})."
    return f"We held on {name}. {_why_text(rec)}".strip()
