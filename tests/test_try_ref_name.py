"""Ticket 25: the /try diff names the rejected reference (venue and title), so the page can say which one."""

from __future__ import annotations

import dataclasses

from mercatrix.domain import DecisionKind, IdentityResult, MatchClass, Prob, RefKey, TryAnswer
from mercatrix.trypanel import _diff
from mercatrix.walking_path import WALKING_PRISM_MARKET, WALKING_REF_MARKET
from mercatrix.web import answer_json


def _ids(m, ref, match):
    return IdentityResult(market=m.market, ref=ref.key, match=match, reasons=("rejected_reference",),
                          venue_read=None, ref_read=None, venue_hash=None, ref_hash=None)


def test_diff_of_the_rejected_reference_carries_its_venue_and_title() -> None:
    m = WALKING_PRISM_MARKET
    ok = WALKING_REF_MARKET
    bad = dataclasses.replace(ok, venue="polymarket", key=RefKey("polymarket", "dip-slug", None),
                              title="Will Bitcoin dip to $60,000 in December?")
    ids = [_ids(m, ok, MatchClass.ADJUSTABLE), _ids(m, bad, MatchClass.DIFFERENT)]  # the live-picker shape
    d = _diff(ids, [ok, bad], m)
    assert d is not None
    assert (d.ref_venue, d.ref_title) == ("polymarket", "Will Bitcoin dip to $60,000 in December?")
    a = TryAnswer(match=MatchClass.ADJUSTABLE, reasons=("quote",), fair=Prob(0.5), u=Prob(0.02),
                  would=DecisionKind.QUOTE, cached=False, label="PAPER", diff=d)
    out = answer_json(a)
    assert out["diff"]["ref_venue"] == "polymarket"
    assert out["diff"]["ref_title"] == "Will Bitcoin dip to $60,000 in December?"
