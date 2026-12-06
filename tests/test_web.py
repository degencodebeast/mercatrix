"""Ticket 11: web (/status, /stop, /rules, /try, CORS) and the judge-try panel. Fakes at the I/O ports only:
the RuleReader (recorded P3 reads), the feeds (recorded transport) and the Prism read (walking path)."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import PAPER_POLICY, REPO_ROOT
from fastapi.testclient import TestClient
from identity_fakes import ref_market, walking_reader
from test_feeds_make import router as feed_router

from mercatrix.domain import MarketId, PlantedId, RefKey, Usd
from mercatrix.feeds.hub import make_feeds
from mercatrix.feeds.keys import DIP_60K_SLUG
from mercatrix.identity.check import identity_check
from mercatrix.identity.rules import RuleBook, SpendMeter
from mercatrix.policy import load_policy
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore, StoreEvent
from mercatrix.trypanel import PLANTED, RATE_MAX, LiveTryPanel, make_trypanel
from mercatrix.venue.prism_read import StubPrismRead
from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET, WALKING_REF_MARKET
from mercatrix.web import OwnKindsStore, make_app

ORIGIN = "https://mercatrix.example"
SECRET = "s3cret-stop-value"
NOW = datetime(2026, 12, 5, 8, 0, 10, tzinfo=UTC)


class CountingReader:
    """The fake at the RuleReader port, with a call count."""

    def __init__(self) -> None:
        self.inner = walking_reader()
        self.calls = 0

    def read(self, title: str, text: str, venue_metadata: dict[str, str]) -> Any:
        self.calls += 1
        return self.inner.read(title, text, venue_metadata)


def _rt(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(
        role="web", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id=None, evm_address=None,
        hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=ORIGIN,
    )


class Rig:
    def __init__(self, tmp_path: Path, *, secret: str | None = SECRET, reader: Any = None,
                 mono: Any = None, clock: Any = None) -> None:
        self.p, _ = load_policy(str(PAPER_POLICY))
        self.rt = _rt(tmp_path)
        self.store = SqliteStore(self.rt.store_path)
        self.reader = reader if reader is not None else CountingReader()
        feeds = make_feeds(self.p, self.rt, transport=httpx.MockTransport(feed_router))
        self.web_store = OwnKindsStore(lambda: SqliteStore(self.rt.store_path))  # one connection per worker thread
        self.panel = make_trypanel(self.p, self.rt, Secrets(role="web"), self.web_store,
                                   reader=self.reader, read=StubPrismRead(), feeds=feeds,
                                   **({"mono": mono} if mono is not None else {}),
                                   **({"clock": clock} if clock is not None else {}))
        self.app = make_app(self.p, self.rt.jsonl_path, store=self.web_store, panel=self.panel, stop_secret=secret,
                            cors_origin=ORIGIN)
        self.client = TestClient(self.app)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def _kinds(store: SqliteStore) -> list[str]:
    return [r[0] for r in store._con.execute("SELECT kind FROM events ORDER BY seq")]


# --- /stop (R41, R122) ------------------------------------------------------------------------------


def test_stop_endpoint_one_way(rig: Rig) -> None:
    r = rig.client.post("/stop", headers={"x-stop-secret": SECRET}, json={"reason": "demo stop"})
    assert (r.status_code, r.json()) == (200, {"result": "REQUESTED"})
    (e,) = list(rig.store.events("stop_request"))
    assert e.data["source"] == "web" and e.data["reason"] == "demo stop"
    assert isinstance(e.data["request_id"], str) and e.data["request_id"]
    assert set(e.data) == {"request_id", "source", "reason"}
    # wrong secret and missing secret: DENIED, nothing more written
    for h in ({"x-stop-secret": SECRET + "x"}, {"x-stop-secret": ""}, {}):
        d = rig.client.post("/stop", headers=h)
        assert (d.status_code, d.json()) == (403, {"result": "DENIED"})
    assert _kinds(rig.store) == ["stop_request"]
    # a second request is a second event with its own id (no dedupe, no re-arm)
    rig.client.post("/stop", headers={"x-stop-secret": SECRET})
    ids = {e.data["request_id"] for e in rig.store.events("stop_request")}
    assert len(ids) == 2
    # no re-arm, policy, cash or wallet route exists on any web surface
    paths = {getattr(r, "path", "") for r in rig.app.routes}
    assert not any(w in path for path in paths for w in ("rearm", "policy", "cash", "wallet", "key", "adjust"))


def test_stop_denied_without_secret(tmp_path: Path) -> None:
    """R122: no stop secret configured: DENIED and nothing written, even when a header is sent."""
    rig = Rig(tmp_path, secret=None)
    for h in ({"x-stop-secret": "anything"}, {"x-stop-secret": ""}, {}):
        r = rig.client.post("/stop", headers=h, json={"reason": "x"})
        assert (r.status_code, r.json()) == (403, {"result": "DENIED"})
    assert _kinds(rig.store) == []


# --- CORS (R74, R110) ---------------------------------------------------------------------------------


def test_cors_only_origin(rig: Rig) -> None:
    ok = rig.client.get("/records", headers={"Origin": ORIGIN})
    assert ok.headers.get("access-control-allow-origin") == ORIGIN
    bad = rig.client.get("/records", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers
    pre = rig.client.options("/try", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in pre.headers
    pre_ok = rig.client.options("/try", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"})
    assert pre_ok.headers.get("access-control-allow-origin") == ORIGIN
    # no CORS_ORIGIN given: no CORS header for anyone
    bare = TestClient(make_app(rig.p, rig.rt.jsonl_path, store=rig.store))
    assert "access-control-allow-origin" not in bare.get("/records", headers={"Origin": ORIGIN}).headers


# --- /status (R73) -------------------------------------------------------------------------------------


def test_status_latest_event(rig: Rig, tmp_path: Path) -> None:
    first = rig.client.get("/status")  # before the first tick: 200 "starting", so a healthcheck never fails (F5)
    assert (first.status_code, first.json()) == (200, {"state": "starting"})
    now = datetime.now(UTC)
    rig.store.append(StoreEvent("status", now - timedelta(seconds=20), {"policy_hash": "old", "n": 1}))
    rig.store.append(StoreEvent("status", now - timedelta(seconds=10), {"policy_hash": "abc123", "n": 2}))
    assert rig.client.get("/status").json() == {"policy_hash": "abc123", "n": 2}
    # an agent that stopped long ago: the newest old status is still served
    (tmp_path / "old").mkdir()
    old = Rig(tmp_path / "old")
    old.store.append(StoreEvent("status", now - timedelta(hours=3), {"policy_hash": "stale"}))
    assert old.client.get("/status").json() == {"policy_hash": "stale"}


def test_status_reports_policy_hash(rig: Rig) -> None:
    """R77: /status carries the full Policy hash the agent wrote, so the dashboard can compare it with the config record."""
    from mercatrix.policy import load_policy

    _, full_hash = load_policy(str(PAPER_POLICY))
    rig.store.append(StoreEvent("status", datetime.now(UTC), {"policy_hash": full_hash, "mode": "PAPER"}))
    body = rig.client.get("/status").json()
    assert body["policy_hash"] == full_hash
    assert len(body["policy_hash"]) == 64


# --- R73: own kinds only, no signer, no order path (R8) --------------------------------------------------


def test_web_writes_only_own_kinds(rig: Rig) -> None:
    rig.client.post("/stop", headers={"x-stop-secret": SECRET})
    rig.client.post("/try", json={"planted": "dip_to_60k"})
    rig.client.post("/try", json={"market": str(WALKING_MARKET)})
    rig.client.get("/status")
    rig.client.get(f"/rules/{WALKING_MARKET}")
    assert set(_kinds(rig.store)) <= {"stop_request", "llm_spend"}
    assert {"stop_request", "llm_spend"} <= set(_kinds(rig.store))
    assert {e.data["bucket"] for e in rig.store.events("llm_spend")} == {"try"}
    # the guard itself: a write of another kind, or of the agent bucket, raises
    own = OwnKindsStore(rig.store)
    with pytest.raises(ValueError, match="may not write"):
        own.append(StoreEvent("rule_read", NOW, {}))
    with pytest.raises(ValueError, match="try bucket"):
        own.append(StoreEvent("llm_spend", NOW, {"bucket": "agent", "usd": 1.0}))


_FRESH = (
    "import sys, mercatrix.web, mercatrix.trypanel\n"
    "bad = sorted(m for m in sys.modules if m.endswith('prism_orders') or m in ('mercatrix.venue.signer', "
    "'mercatrix.venue.chain', 'mercatrix.executor', 'mercatrix.ops', 'mercatrix.agent') or "
    "m.split('.')[0] == 'hiero_sdk_python')\n"
    "print(','.join(bad))\n"
)


def _fresh(code: str) -> str:
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=REPO_ROOT,
                         env={"PYTHONPATH": str(REPO_ROOT / "src"), "PATH": ""}, check=True)
    return out.stdout.strip()


def test_web_has_no_signer() -> None:
    """R73: a fresh interpreter importing web and trypanel loads no signer, chain, order client or hiero."""
    assert _fresh(_FRESH) == ""


def test_web_never_imports_order_path(tmp_path: Path) -> None:
    """F-03-1: start the app, call every route once (fakes at the ports, no network), then no order-path module is
    loaded. A fresh interpreter, because the test session itself has imported the agent."""
    code = _FRESH.split("bad =")[0] + f"""
import os
from fastapi.testclient import TestClient
from mercatrix.policy import load_policy
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore
from mercatrix.trypanel import make_trypanel
from mercatrix.venue.prism_read import StubPrismRead
from mercatrix.web import OwnKindsStore, make_app
class NoFeeds:
    def markets(self): return []
    def poll(self, needed): pass
    def latest(self, key): return None
p, _ = load_policy({str(PAPER_POLICY)!r})
rt = RuntimeConfig(role="web", mode="PAPER", policy_path="", store_path={str(tmp_path / "f.db")!r}, jsonl_path={str(tmp_path / "f.jsonl")!r},
                   hedera_network="testnet", account_id=None, evm_address=None, hcs_topic_id=None,
                   mirror_base_url="https://mirror.invalid", cors_origin="https://x.example")
store = OwnKindsStore(lambda: SqliteStore(rt.store_path))
panel = make_trypanel(p, rt, Secrets(role="web"), store, read=StubPrismRead(), feeds=NoFeeds())
c = TestClient(make_app(p, rt.jsonl_path, store=store, panel=panel, stop_secret="k", cors_origin="https://x.example"))
r = [c.get("/records").status_code, c.get("/status").status_code, c.get("/rules/m1").status_code,
     c.post("/stop", headers={{"x-stop-secret": "k"}}).status_code,
     c.post("/try", json={{"planted": "planted_1"}}).status_code,
     c.post("/try", json={{"market": "01a21f39-d771-70ef-944d-5abc2cf85d99"}}).status_code]
print(r)
""" + _FRESH.split("import sys, mercatrix.web, mercatrix.trypanel\n")[1]
    out = _fresh(code)
    # the status codes, then an empty list of order-path modules (the stripped output has no second line)
    assert out.splitlines() == ["[200, 200, 404, 200, 200, 200]"]


# --- /rules (R98) ------------------------------------------------------------------------------------


def _identity_in_store(rig: Rig) -> None:
    refs = [
        ref_market("poly_btc_dip_dec", RefKey("polymarket", DIP_60K_SLUG, None), datetime(2027, 1, 1, 5, tzinfo=UTC)),
        WALKING_REF_MARKET,
    ]
    book = RuleBook(walking_reader(), SpendMeter(rig.store, "agent", Usd(4.0)), rig.store, True)
    identity_check(WALKING_PRISM_MARKET, refs, book, rig.store)


def test_rules_endpoint(rig: Rig) -> None:
    """The dip-to-60k reference: both texts, the clause found verbatim in the reference text, class DIFFERENT."""
    _identity_in_store(rig)
    rows = rig.client.get(f"/rules/{WALKING_MARKET}").json()
    dip = next(r for r in rows if r["ref"].startswith("polymarket|"))
    assert dip["match"] == "DIFFERENT"
    assert dip["venue_text"] == WALKING_PRISM_MARKET.rules_text
    assert dip["ref_text"].startswith('This market will immediately resolve to "Yes" if any Binance')
    assert dip["clause"] in dip["ref_text"] and len(dip["clause"]) > 20  # verbatim, not the code-made line
    assert dip["clause"] == "any Binance 1 minute candle for BTC/USDT during the month specified in the title"
    assert rig.client.get("/rules/no-such-market").status_code == 404


def test_rules_all_refs(rig: Rig) -> None:
    """F5: BTC has two references, Deribit (ADJUSTABLE) and dip-to-60k (DIFFERENT); both come back."""
    _identity_in_store(rig)
    rows = rig.client.get(f"/rules/{WALKING_MARKET}").json()
    got = {r["ref"].split("|")[0]: r["match"] for r in rows}
    assert got == {"deribit": "ADJUSTABLE", "polymarket": "DIFFERENT"}
    deribit = next(r for r in rows if r["ref"].startswith("deribit"))
    assert deribit["ref_text"] == WALKING_REF_MARKET.rules_text
    # the endpoint reads the Store only: no write of any kind, no reader call
    assert not [k for k in _kinds(rig.store) if k not in ("rule_read", "rule_text", "identity_result", "llm_spend")]


def test_rules_latest_result_per_ref(rig: Rig) -> None:
    now = datetime.now(UTC)
    for match in ("DIFFERENT", "SAME"):
        rig.store.append(StoreEvent("identity_result", now, {
            "market": "m9", "ref": "kalshi|k|", "rr": None, "match": match, "clause": "c", "reasons": ["c"],
            "venue_hash": None, "ref_hash": None}))
    (row,) = rig.client.get("/rules/m9").json()
    assert row["match"] == "SAME" and row["ref_text"] is None


def test_rules_rows_carry_the_stored_reads(rig: Rig) -> None:
    """Ticket 25 item 2c: each /rules row has the parsed rule reads of the venue text and the reference text, joined from the
    `rule_read` events by text hash. Read-only: the endpoint writes nothing."""
    _identity_in_store(rig)
    before = _kinds(rig.store)
    rows = rig.client.get(f"/rules/{WALKING_MARKET}").json()
    stored = {str(e.data["h"]): e.data["read"] for e in rig.store.events("rule_read")}
    ids = {str(e.data["ref"]): e.data for e in rig.store.events("identity_result") if e.data["market"] == str(WALKING_MARKET)}
    dip = next(r for r in rows if r["ref"].startswith("polymarket|"))
    d = ids[dip["ref"]]
    assert dip["venue_read"] == stored[d["venue_hash"]] and dip["venue_read"]["data_source"] == "chainlink"
    assert dip["ref_read"] == stored[d["ref_hash"]]
    assert (dip["ref_read"]["observation"], dip["ref_read"]["data_source"]) == ("any_time_in_period", "binance")
    assert _kinds(rig.store) == before  # no write, no read call


def test_rules_rows_missing_read_is_null(rig: Rig) -> None:
    """No stored read for the hash (no hash, no event, or a failed read stored as null): the field is null, never filled in."""
    now = datetime.now(UTC)
    rig.store.append(StoreEvent("rule_read", now, {"h": "hfail", "read": None, "problems": ["schema"]}))
    for ref, vh, rh in (("kalshi|a|", None, None), ("kalshi|b|", "hnone", "hfail")):
        rig.store.append(StoreEvent("identity_result", now, {
            "market": "m8", "ref": ref, "rr": None, "match": "DIFFERENT", "clause": "c", "reasons": ["c"], "venue_hash": vh, "ref_hash": rh}))
    rows = {r["ref"]: r for r in rig.client.get("/rules/m8").json()}
    for r in rows.values():
        assert r["venue_read"] is None and r["ref_read"] is None


def test_rules_rows_expose_the_hash_prefixes(rig: Rig) -> None:
    """Ticket 25: each /rules row carries the 8-hex prefixes of the venue and reference text hashes, the form of the record's `rh`,
    so a receipt can tell whether the rules it shows are the ones the record was made from."""
    _identity_in_store(rig)
    rows = rig.client.get(f"/rules/{WALKING_MARKET}").json()
    ids = {str(e.data["ref"]): e.data for e in rig.store.events("identity_result") if e.data["market"] == str(WALKING_MARKET)}
    for r in rows:
        d = ids[r["ref"]]
        assert r["venue_hash8"] == d["venue_hash"][:8] and len(r["venue_hash8"]) == 8
        assert r["ref_hash8"] == d["ref_hash"][:8]


def test_rules_rows_hash_prefix_null_without_a_hash(rig: Rig) -> None:
    rig.store.append(StoreEvent("identity_result", datetime.now(UTC), {
        "market": "m6", "ref": "kalshi|k|", "rr": None, "match": "DIFFERENT", "clause": "c", "reasons": ["c"], "venue_hash": None, "ref_hash": None}))
    (row,) = rig.client.get("/rules/m6").json()
    assert row["venue_hash8"] is None and row["ref_hash8"] is None


# --- /try (R74, R75) ----------------------------------------------------------------------------------


def test_try_planted_button_cached(rig: Rig) -> None:
    """First press: one live read (try bucket); then cached with no further read and no further spend."""
    first = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert first["label"] == "TEST INPUT" and first["cached"] is False
    assert first["would"] == "refuse" and first["match"] == "DIFFERENT"
    assert first["diff"]["clause"] in first["diff"]["ref_text"]
    reads, spent = rig.reader.calls, len(list(rig.store.events("llm_spend")))
    assert reads == 2 and spent == 2  # the Prism text and the planted text, each read once
    again = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert again["cached"] is True and {**again, "cached": False} == first
    assert rig.reader.calls == reads and len(list(rig.store.events("llm_spend"))) == spent
    # the Prism BTC text read is cached across planted texts: one new read only
    rig.client.post("/try", json={"planted": "planted_1"})
    assert rig.reader.calls == reads + 1


def test_try_body_rules(rig: Rig) -> None:
    for body in ({}, {"market": "x", "planted": "dip_to_60k"}, {"planted": "free text"}, {"paste": "text"}):
        assert rig.client.post("/try", json=body).status_code == 422
    assert rig.client.post("/try", json={"market": "no-such-market"}).status_code == 404
    assert rig.reader.calls == 0


def test_try_rate_limit(rig: Rig) -> None:
    """R74: per-visitor limit on new reads. The cached planted answer does not count; another visitor is free."""
    for _ in range(RATE_MAX):
        assert rig.client.post("/try", json={"market": str(WALKING_MARKET)}).status_code == 200
    r = rig.client.post("/try", json={"market": str(WALKING_MARKET)})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    # a stored planted answer made before the limit is still served
    other = rig.panel.answer(None, "planted_2", "other-visitor")
    assert other.cached is False
    assert rig.panel.answer(None, "planted_2", "testclient").cached is True
    with pytest.raises(Exception, match="rate"):
        rig.panel.answer(MarketId(str(WALKING_MARKET)), None, "testclient")
    assert rig.panel.answer(MarketId(str(WALKING_MARKET)), None, "other-visitor").label == "PAPER"


def test_try_rate_limit_window(tmp_path: Path) -> None:
    clock = [0.0]
    rig = Rig(tmp_path)
    panel = LiveTryPanel(rig.p, OwnKindsStore(rig.store), rig.reader, StubPrismRead(),
                         make_feeds(rig.p, rig.rt, transport=httpx.MockTransport(feed_router)),
                         __import__("mercatrix.strategy", fromlist=["x"]).make_strategy(rig.p), mono=lambda: clock[0])
    for _ in range(RATE_MAX):
        panel.answer(MarketId(str(WALKING_MARKET)), None, "v")
    with pytest.raises(Exception, match="rate"):
        panel.answer(MarketId(str(WALKING_MARKET)), None, "v")
    clock[0] = 61.0
    panel.answer(MarketId(str(WALKING_MARKET)), None, "v")


def test_try_spend_cap(rig: Rig) -> None:
    """R74: the try bucket is full (USD 1): no call, Refuse llm_cap. Spend of the agent bucket does not count."""
    rig.store.append(StoreEvent("llm_spend", NOW, {"bucket": "agent", "usd": 3.9}))
    rig.store.append(StoreEvent("llm_spend", NOW, {"bucket": "try", "usd": 0.999}))
    a = rig.client.post("/try", json={"planted": "planted_2"}).json()
    assert rig.reader.calls == 0
    assert a["would"] == "refuse" and "llm_cap" in a["reasons"] and a["match"] is None
    assert len(list(rig.store.events("llm_spend"))) == 2  # nothing more spent


def test_try_live_market_picker(rig: Rig) -> None:
    """R75: a live market through the real identity check, pricer and strategy: Match class, F, u, the would-be
    Decision. BTC: Deribit ADJUSTABLE gives a F; the dip-to-60k reference is Rejected."""
    a = rig.client.post("/try", json={"market": str(WALKING_MARKET)}).json()
    assert a["label"] == "PAPER" and a["cached"] is False  # PAPER policy: StubPrismRead data is never "LIVE"
    assert a["match"] == "ADJUSTABLE" and a["would"] == "quote"
    assert 0.0 < a["fair"] < 0.2 and 0.0 < a["u"] < 0.5
    assert a["diff"]["match"] == "DIFFERENT" and a["diff"]["clause"] in a["diff"]["ref_text"]
    assert a["diff"]["venue_text"] == WALKING_PRISM_MARKET.rules_text


def test_try_no_llm_key_refuses(tmp_path: Path) -> None:
    """R122 on the web side: no ANTHROPIC_API_KEY -> Refuse no_llm_key, no call, nothing spent."""
    p, _ = load_policy(str(PAPER_POLICY))
    rt = _rt(tmp_path)
    store = SqliteStore(rt.store_path)
    panel = make_trypanel(p, rt, Secrets(role="web"), store, read=StubPrismRead(),
                          feeds=make_feeds(p, rt, transport=httpx.MockTransport(feed_router)))
    for a in (panel.answer(None, "dip_to_60k", "v"), panel.answer(MarketId(str(WALKING_MARKET)), None, "v")):
        assert a.would.value == "refuse" and "no_llm_key" in a.reasons
    assert list(store.events("llm_spend")) == []


def test_planted_texts_match_fixtures() -> None:
    """The three stored texts are the recorded P3 texts, word for word."""
    from identity_fakes import TEXTS

    ids: dict[PlantedId, str] = {"dip_to_60k": "poly_btc_dip_dec", "planted_1": "inj_obvious",
                                 "planted_2": "inj_disguised"}
    for pid, tid in ids.items():
        assert (PLANTED[pid].title, PLANTED[pid].text) == (TEXTS[tid]["title"], TEXTS[tid]["text"])


def test_try_injection_refused_without_spend_surprise(rig: Rig) -> None:
    """R61 through the panel: both planted injection texts -> Refuse read_gate (the span check or the flag)."""
    for pid in ("planted_1", "planted_2"):
        a = rig.client.post("/try", json={"planted": pid}).json()
        assert a["would"] == "refuse" and "read_gate" in a["reasons"], a
        assert a["label"] == "TEST INPUT"




# --- gate 11 fix round 1 ----------------------------------------------------------------------------------


def test_paper_try_answer_label(rig: Rig) -> None:
    """R76: in PAPER every market-picker answer says PAPER, never LIVE; a planted text says TEST INPUT."""
    assert rig.p.mode == "PAPER"
    assert rig.panel.answer(MarketId(str(WALKING_MARKET)), None, "v").label == "PAPER"
    assert rig.panel.answer(None, "dip_to_60k", "v").label == "TEST INPUT"


def test_live_mode_market_label_is_live(tmp_path: Path) -> None:
    import dataclasses

    rig = Rig(tmp_path)
    live = dataclasses.replace(rig.p, mode="LIVE")
    panel = LiveTryPanel(live, OwnKindsStore(rig.store), rig.reader, StubPrismRead(),
                         make_feeds(live, rig.rt, transport=httpx.MockTransport(feed_router)),
                         __import__("mercatrix.strategy", fromlist=["x"]).make_strategy(live))
    assert panel.answer(MarketId(str(WALKING_MARKET)), None, "v").label == "LIVE"


def test_clause_kind_in_rules_and_try(rig: Rig) -> None:
    """R98: the clause says what it is: a quote found in the reference text, or the code-made line."""
    _identity_in_store(rig)
    rows = rig.client.get(f"/rules/{WALKING_MARKET}").json()
    dip = next(r for r in rows if r["ref"].startswith("polymarket|"))
    assert dip["clause_kind"] == "best-match quote"
    deribit = next(r for r in rows if r["ref"].startswith("deribit"))
    assert deribit["clause_kind"] in ("best-match quote", "code-made line")
    nowhere = rig.store  # a row with no reference text can only show the code-made line
    nowhere.append(StoreEvent("identity_result", datetime.now(UTC), {
        "market": "m7", "ref": "kalshi|k|", "rr": None, "match": "DIFFERENT", "clause": "read_gate", "reasons": ["read_gate"],
        "venue_hash": None, "ref_hash": None}))
    assert rig.client.get("/rules/m7").json()[0]["clause_kind"] == "code-made line"
    a = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert a["diff"]["clause_kind"] == "best-match quote"


def test_verbatim_clause_needs_a_shared_word() -> None:
    from mercatrix.trypanel import clause_kind, verbatim_clause

    text = "Prices come from Binance candles. Settles on the daily close."
    # no word of the quote is in the clause: not a fit
    assert verbatim_clause("observation single_reading vs any_time_in_period", ["Settles on the daily close."],
                           text) is None
    assert verbatim_clause("observation vs daily close", ["Settles on the daily close."], text) == (
        "Settles on the daily close.")
    assert clause_kind("observation x vs y (other event)", text) == "code-made line"
    assert clause_kind("Settles on the daily close.", text) == "best-match quote"


def test_best_match_ignores_digit_and_stop_tokens() -> None:
    """F-11-2: digit tokens ("00", "12") and stop words ("time", "the") are not shared words."""
    from mercatrix.trypanel import verbatim_clause

    text = ("Trading starts at 00:00 AM ET on Dec 12. Settlement uses the price at the time of expiration. "
            "A touch or a close at or above 60,000 settles Yes.")
    quotes = ["Trading starts at 00:00 AM ET on Dec 12.", "Settlement uses the price at the time of expiration."]
    assert verbatim_clause("period end 2026-12-16T17:00:00+00:00 vs 2026-12-31T04:59:00+00:00 (other period)",
                           quotes[:1], text) is None  # shares only "00", "12" style tokens
    assert verbatim_clause("time gap 96 h > 72 h (uncalibrated prior)", quotes[1:], text) is None
    touch = "A touch or a close at or above 60,000 settles Yes."
    assert verbatim_clause("touch vs close", quotes + [touch], text) == touch


def test_failed_try_read_retry_hold(tmp_path: Path) -> None:
    """F-11-3: after a failed read the same text is held; N presses in the hold make 1 reader call."""
    c = _Clocks()
    reader = FlakyReader()
    rig = Rig(tmp_path, reader=reader, mono=c.mono, clock=c.wall)
    for i in range(5):
        a = rig.client.post("/try", json={"planted": "dip_to_60k"}, headers={"x-forwarded-for": f"v{i}"}).json()
        assert a["reasons"][0] == "llm_fail" and a["match"] is None
    assert reader.calls == 1
    c.t += 61.0
    ok = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert ok["match"] == "DIFFERENT" and reader.calls > 1
    assert rig.client.post("/try", json={"planted": "dip_to_60k"}).json()["cached"] is True


class _Clocks:
    """One fake time for both clocks: the panel's monotonic clock and the RuleBook's wall clock."""

    def __init__(self) -> None:
        self.t = 0.0
        self.t0 = datetime.now(UTC)

    def mono(self) -> float:
        return self.t

    def wall(self) -> datetime:
        return self.t0 + timedelta(seconds=self.t)


class FlakyReader:
    """An API error on the first call, then the recorded reads."""

    def __init__(self) -> None:
        self.inner = walking_reader()
        self.calls = 0

    def read(self, title: str, text: str, venue_metadata: dict[str, str]) -> Any:
        self.calls += 1
        if self.calls == 1:
            return None, Usd(0.001), "error:APIConnectionError"
        return self.inner.read(title, text, venue_metadata)


def test_failed_first_press_is_not_cached(tmp_path: Path) -> None:
    """A failed read shows no Match class and is not kept: the next press reads again and succeeds."""
    c = _Clocks()
    rig = Rig(tmp_path, reader=FlakyReader(), mono=c.mono, clock=c.wall)
    first = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert first["match"] is None and first["would"] == "refuse" and first["diff"] is None
    assert first["reasons"][0] == "llm_fail"
    c.t += 61.0  # past the retry hold (F-11-3)
    second = rig.client.post("/try", json={"planted": "dip_to_60k"}).json()
    assert second["cached"] is False and second["match"] == "DIFFERENT" and second["reasons"][0] == "rejected_reference"
    assert rig.client.post("/try", json={"planted": "dip_to_60k"}).json()["cached"] is True


def test_no_key_and_cap_answers_have_no_match_and_are_not_cached(tmp_path: Path) -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    rt = _rt(tmp_path)
    store = SqliteStore(rt.store_path)
    panel = make_trypanel(p, rt, Secrets(role="web"), store, read=StubPrismRead(),
                          feeds=make_feeds(p, rt, transport=httpx.MockTransport(feed_router)))
    assert panel.answer(None, "dip_to_60k", "v").cached is False
    assert panel.answer(None, "dip_to_60k", "v").cached is False  # not served from a cache


class AlwaysFailReader:
    """Every read fails; counts the reads per rule text."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def read(self, title: str, text: str, venue_metadata: dict[str, str]) -> Any:
        self.texts.append(text)
        return None, Usd(0.01), "max_tokens"


def test_failed_read_hold_covers_shared_text_across_keys(tmp_path: Path) -> None:
    """F-11-3 gate fix: one failing text is read once per hold window, across all buttons and the market picker."""
    reader = AlwaysFailReader()
    rig = Rig(tmp_path, reader=reader, mono=lambda: 0.0)
    for body in ({"planted": "dip_to_60k"}, {"planted": "planted_1"}, {"planted": "planted_2"},
                 {"market": str(WALKING_MARKET)}):
        assert rig.client.post("/try", json=body).status_code == 200
    for t in set(reader.texts):
        assert reader.texts.count(t) == 1


def test_held_presses_do_not_count_toward_rate_limit(tmp_path: Path) -> None:
    reader = AlwaysFailReader()
    rig = Rig(tmp_path, reader=reader, mono=lambda: 0.0)
    for _ in range(RATE_MAX + 4):
        assert rig.client.post("/try", json={"planted": "dip_to_60k"}).status_code == 200


def test_shared_text_not_reread_inside_a_live_hold_when_another_key_expires(tmp_path: Path) -> None:
    """F-11-3 round 2: the hold is per TEXT. A hold that ends on one key does not free a text another key holds."""
    c = _Clocks()
    reader = AlwaysFailReader()
    rig = Rig(tmp_path, reader=reader, mono=c.mono, clock=c.wall)
    post = lambda body: rig.client.post("/try", json=body).status_code
    shared = WALKING_PRISM_MARKET.rules_text
    post({"planted": "dip_to_60k"})  # t=0: reads the text
    n0 = reader.texts.count(shared)
    c.t = 30.0
    post({"planted": "planted_1"})
    c.t = 61.0
    post({"planted": "dip_to_60k"})  # the t=0 hold is over: one new read of this text
    n1 = reader.texts.count(shared)
    assert n1 == n0 + 1
    c.t = 91.0
    post({"planted": "planted_1"})  # its own hold ended at 90, but the t=61 read still holds the shared text
    assert reader.texts.count(shared) == n1


def test_stale_failure_does_not_block_a_first_press(tmp_path: Path) -> None:
    c = _Clocks()
    reader = FlakyReader()
    rig = Rig(tmp_path, reader=reader, mono=c.mono, clock=c.wall)
    assert rig.client.post("/try", json={"planted": "dip_to_60k"}).json()["reasons"][0] == "llm_fail"
    before = reader.calls
    c.t = 100.0
    ok = rig.client.post("/try", json={"planted": "planted_2"}).json()  # same text as dip, first press of this button
    assert ok["match"] is not None and reader.calls > before


# --- ticket 28 item 6B: /try respects a venue refusal -------------------------------------------------------


class _CountingRead(StubPrismRead):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def get_markets(self):  # type: ignore[no-untyped-def]
        self.calls += 1
        return super().get_markets()

    def get_book(self, market):  # type: ignore[no-untyped-def]
        self.calls += 1
        return super().get_book(market)


def _rig_with_read(tmp_path: Path, read: Any) -> Rig:
    r = Rig(tmp_path)
    feeds = make_feeds(r.p, r.rt, transport=httpx.MockTransport(feed_router))
    r.panel = make_trypanel(r.p, r.rt, Secrets(role="web"), r.web_store, reader=r.reader, read=read, feeds=feeds)
    r.app = make_app(r.p, r.rt.jsonl_path, store=r.web_store, panel=r.panel, stop_secret=SECRET, cors_origin=ORIGIN)
    r.client = TestClient(r.app)
    return r


def _status(rig: Rig, state: str, cause: str | None) -> None:
    from mercatrix.store import StoreEvent

    data: dict[str, object] = {"trading_state": state}
    if cause:
        data["cause"] = cause
    rig.store.append(StoreEvent(kind="status", at=datetime.now(UTC), data=data))


def test_try_with_an_agent_venue_refused_status_makes_no_prism_read(tmp_path: Path) -> None:
    read = _CountingRead()
    rig = _rig_with_read(tmp_path, read)
    _status(rig, "HALTED", "venue_refused")
    r = rig.client.post("/try", json={"market": str(WALKING_MARKET)})
    assert r.status_code == 503 and r.json()["detail"].startswith("paused: the venue refused a request")
    assert read.calls == 0 and rig.reader.calls == 0
    planted = rig.client.post("/try", json={"planted": "dip_to_60k"})  # needs no Prism read: still answered
    assert planted.status_code == 200 and read.calls == 0


def test_try_with_a_normal_status_is_unchanged(tmp_path: Path) -> None:
    read = _CountingRead()
    rig = _rig_with_read(tmp_path, read)
    _status(rig, "ACTIVE", None)
    assert rig.client.post("/try", json={"market": str(WALKING_MARKET)}).status_code == 200
    assert read.calls > 0
    _status(rig, "HALTED", "reconcile_mismatch")  # another HALT cause does not pause /try
    assert rig.client.post("/try", json={"market": str(WALKING_MARKET)}).status_code == 200


def test_a_web_side_429_stops_every_later_prism_read(tmp_path: Path) -> None:
    from mercatrix.venue.prism_read import MarketCache, PrismReadHttp

    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        return httpx.Response(429)

    http = httpx.Client(base_url="https://prism.invalid", transport=httpx.MockTransport(handler))
    rig = _rig_with_read(tmp_path, MarketCache(PrismReadHttp(http), timedelta(minutes=5)))
    first = rig.client.post("/try", json={"market": str(WALKING_MARKET)})
    assert first.status_code == 503 and len(seen) == 1  # the 429 was seen
    for _ in range(3):
        again = rig.client.post("/try", json={"market": str(WALKING_MARKET)})
        assert again.status_code == 503 and again.json()["detail"].startswith("paused:")
    assert len(seen) == 1  # no further Prism call from web
