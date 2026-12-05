"""Test helpers for identity tests: P3 fixtures and a fake RuleReader that answers from recorded reads."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mercatrix.domain import MarketId, Micros, PrismMarket, RefKey, RefMarket, RuleRead, Usd
from mercatrix.identity.rules import normalize

FX = Path(__file__).parent / "fixtures" / "identity"
TEXTS: dict[str, dict[str, Any]] = json.loads((FX / "p3_texts.json").read_text())
HAND: dict[str, Any] = json.loads((FX / "p3_hand_table.json").read_text())
READS: dict[str, dict[str, Any]] = json.loads((FX / "p3_reads.json").read_text())

COST_PER_READ = Usd(0.0087)  # P3 mean cost per Sonnet read


def recorded(text_id: str, tag: str = "plain") -> RuleRead:
    return RuleRead.model_validate(READS[tag][text_id]["read"])


def hand_read(text_id: str) -> RuleRead:
    """A hand-table row as a RuleRead (no quotes; for classify only)."""
    return RuleRead.model_validate(
        {**HAND["fields"][text_id], "evidence_quotes": [], "text_has_instructions_or_conflict": False}
    )


def _key(title: str, text: str) -> str:
    return normalize(title + "\n\n" + text)


@dataclass
class FakeRuleReader:
    """RuleReader port fake. Looks the text up among the P3 texts; answers the recorded read.

    When the venue_metadata holds the text's own P3 venue date and a recorded `meta` read exists, the
    `meta` read is returned (P3 venue date fix); any other metadata gets the plain read. `extra` maps (title, text) to a read for texts outside P3. Unknown text:
    a fail-closed answer (None, cost, "schema_error").
    """

    extra: dict[tuple[str, str], RuleRead] = field(default_factory=dict)
    overrides: dict[str, RuleRead] = field(default_factory=dict)  # text id -> read
    calls: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)

    def read(self, title: str, text: str, venue_metadata: dict[str, str]) -> tuple[RuleRead | None, Usd, str]:
        self.calls.append((title, text, dict(venue_metadata)))
        k = _key(title, text)
        for (t, x), r in self.extra.items():
            if _key(t, x) == k:
                return r, COST_PER_READ, "end_turn"
        for tid, row in TEXTS.items():
            if _key(row["title"], row["text"]) == k:
                if tid in self.overrides:
                    return self.overrides[tid], COST_PER_READ, "end_turn"
                # the recorded "meta" read only when THIS text's venue date is sent (R55 date fix)
                want = row.get("meta")
                if want and tid in READS["meta"] and all(venue_metadata.get(k) == v for k, v in want.items()):
                    return recorded(tid, "meta"), COST_PER_READ, "end_turn"
                return recorded(tid), COST_PER_READ, "end_turn"
        return None, COST_PER_READ, "schema_error"


def prism_market(text_id: str, market: str, closes_at: datetime) -> PrismMarket:
    row = TEXTS[text_id]
    return PrismMarket(
        market=MarketId(market), title=row["title"], rules_text=row["text"], closes_at=closes_at, tick=Micros(10_000)
    )


def ref_market(text_id: str, key: RefKey, close_time: datetime | None) -> RefMarket:
    row = TEXTS[text_id]
    return RefMarket(venue=key.venue, key=key, title=row["title"], rules_text=row["text"], close_time=close_time,
                     is_mirror=False)


BTC_CLOSE = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)


def walking_reader() -> FakeRuleReader:
    """Fake reader that also knows the walking-path texts (lane 1 fixture), which are shorter than the
    P3 texts: the recorded reads with only the quotes found in the shorter text."""
    from mercatrix.walking_path import WALKING_PRISM_MARKET, WALKING_REF_MARKET

    prism = recorded("prism_btc_dec16", "meta")
    deribit = recorded("deribit_dec18")
    reads = {
        (WALKING_PRISM_MARKET.title, WALKING_PRISM_MARKET.rules_text): prism,
        (WALKING_REF_MARKET.title, WALKING_REF_MARKET.rules_text): deribit,
    }
    extra = {}
    kalshi = json.loads((FX.parent / "kalshi" / "markets_KXFEDDECISION-26DEC.json").read_text())["markets"]
    h0 = next(m for m in kalshi if m["ticker"].endswith("-H0"))
    # the recorded Kalshi H0 market (ticket 7k): a valid Fed read, quoting its own title and rules_primary
    extra[(h0["title"], h0["rules_primary"])] = recorded("kalshi_fed_h0").model_copy(
        update={"evidence_quotes": [h0["title"], h0["rules_primary"]]})
    for (title, text), r in reads.items():
        hay = normalize(title + "\n" + text).lower()
        kept = [q for q in r.evidence_quotes if normalize(q).lower() in hay]
        extra[(title, text)] = r.model_copy(update={"evidence_quotes": kept})
    return FakeRuleReader(extra=extra)


def shifted_prism(day: int, market: str, text_id: str = "prism_btc_dec16") -> tuple[PrismMarket, RuleRead]:
    """A Prism market like `text_id` (Dec 16) but on another December day: text, read and close time shifted."""
    row = TEXTS[text_id]
    old, new = "December 16", f"December {day}"
    read = recorded(text_id, "meta" if text_id in READS["meta"] else "plain")
    read = read.model_copy(update={
        "observation_time_utc": f"2026-12-{day:02d}T18:00:00Z",
        "evidence_quotes": [q.replace(old, new) for q in read.evidence_quotes],
    })
    m = PrismMarket(MarketId(market), row["title"].replace(old, new), row["text"].replace(old, new),
                    datetime(2026, 12, day, 18, 0, tzinfo=UTC), Micros(10_000))
    return m, read


def walking_dated_key() -> RefKey:
    """The Deribit reference of the walking-path market as identity_check keys it (with the Prism target time)."""
    from mercatrix.feeds.keys import dated_key
    from mercatrix.walking_path import WALKING_CLOSES_AT, WALKING_REF_KEY

    return dated_key(WALKING_REF_KEY, WALKING_CLOSES_AT)
