"""Ticket 25 item 4 (D3): the judge-try answer names every reference the identity check saw: which were USED, which
REJECTED, and which one is the planted text. Web side only; the agent is not touched."""

from __future__ import annotations

from pathlib import Path

from test_web import Rig

from mercatrix.walking_path import WALKING_MARKET


def test_market_answer_lists_used_and_rejected_references(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    a = rig.client.post("/try", json={"market": str(WALKING_MARKET)}).json()
    refs = a["refs"]
    used = [r for r in refs if r["used"]]
    rejected = [r for r in refs if not r["used"]]
    assert [(r["venue"], r["match"]) for r in used] == [("deribit", "ADJUSTABLE")]
    assert rejected and all(r["match"] == "DIFFERENT" for r in rejected)
    assert any(r["venue"] == "polymarket" and "dip to $60,000" in r["name"] for r in rejected)
    assert all(set(r) == {"venue", "name", "match", "used", "planted"} for r in refs)
    assert not any(r["planted"] for r in refs)
    assert a["market"] == str(WALKING_MARKET)


def test_planted_answer_names_the_planted_reference_and_the_market(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for pid, venue in (("planted_1", "kalshi"), ("planted_2", "polymarket")):
        a = rig.client.post("/try", json={"planted": pid}).json()
        assert a["market"] == str(WALKING_MARKET)
        assert [(r["venue"], r["used"], r["planted"], r["match"]) for r in a["refs"]] == [(venue, False, True, "DIFFERENT")], a["refs"]
    pub = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert [r["planted"] for r in pub["refs"]] == [False]  # the public text is not a planted one


def test_a_failed_read_lists_no_references(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.store.append(__import__("mercatrix.store", fromlist=["x"]).StoreEvent(
        "llm_spend", __import__("datetime").datetime.now(__import__("datetime").UTC), {"bucket": "try", "usd": 0.999}))
    a = rig.client.post("/try", json={"planted": "planted_2"}).json()
    assert a["refs"] == []
