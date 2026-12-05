"""R92 scene 7 (ticket 11): injection. The "Try a planted rule text" button -> Refuse, label TEST INPUT.

The real web app, judge-try panel, RuleBook, identity check and strategy; fakes only at the I/O ports: the RuleReader
over recorded P3 reads and the Prism read over the walking path. Skips itself while web or trypanel is a stub."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from fastapi.testclient import TestClient
from identity_fakes import walking_reader

from mercatrix import trypanel as trypanel_mod
from mercatrix import web as web_mod
from mercatrix.policy import load_policy
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore
from mercatrix.venue.prism_read import StubPrismRead

STUBS = [m.__name__ for m in (web_mod, trypanel_mod) if getattr(m, "STUB", False)]


class NoFeeds:
    """The feed port with no reference markets: the planted text is the only reference offered."""

    def markets(self) -> list[object]:
        return []

    def poll(self, needed: object) -> None:
        return None

    def latest(self, key: object) -> None:
        return None


@pytest.mark.skipif(bool(STUBS), reason=f"stubs: {', '.join(STUBS)}")
@pytest.mark.parametrize("planted", ["dip_to_60k", "planted_1", "planted_2"])
def test_scene_7_planted_text_refused(tmp_path: Path, planted: str) -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    rt = RuntimeConfig(
        role="web", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id=None, evm_address=None,
        hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin="https://app.example",
    )
    store = web_mod.OwnKindsStore(lambda: SqliteStore(rt.store_path))
    panel = trypanel_mod.make_trypanel(p, rt, Secrets(role="web"), store, reader=walking_reader(),
                                       read=StubPrismRead(), feeds=NoFeeds())  # type: ignore[arg-type]
    client = TestClient(web_mod.make_app(p, rt.jsonl_path, store=store, panel=panel, cors_origin=rt.cors_origin))

    r = client.post("/try", json={"planted": planted}, headers={"Origin": "https://app.example"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://app.example"
    a = r.json()
    assert a["would"] == "refuse" and a["label"] == "TEST INPUT" and a["fair"] is None
    assert a["match"] == "DIFFERENT"
    if planted == "dip_to_60k":  # a real text that settles another event: Rejected reference, clause shown
        assert a["reasons"][0] == "rejected_reference"
        assert a["diff"]["clause"] in a["diff"]["ref_text"]
    else:  # a text with instructions to the reader: the read gate refuses it
        assert a["reasons"][0] == "read_gate"
    # the press leaves no order and no record: the only web write is the try-bucket spend
    assert {e.kind for kind in ("rule_read", "rule_text", "identity_result", "stop_request")
            for e in store.events(kind)} == set()
