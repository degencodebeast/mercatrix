"""Ticket 26 part B: GET /live/{market} is built ONLY from the newest /status (books, ref_prices, fair). The web role reads
nothing outward. No network, no outward client."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import PAPER_POLICY, REPO_ROOT
from fastapi.testclient import TestClient

from mercatrix.domain import MarketId
from mercatrix.livemarket import STALE_S, LiveMarket, UnknownLiveMarket
from mercatrix.policy import load_policy
from mercatrix.web import make_app

M = "01a21f39-d771-70ef-944d-5abc2cf85d99"
T0 = datetime(2026, 12, 5, 9, 0, 0, tzinfo=UTC)


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def tick(self, s: float) -> None:
        self.now += timedelta(seconds=s)


def status(book_age: float = 4, ref_age: float = 8, **over: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "at": iso(T0),
        "markets": [{"market": M, "fair": 0.61, "u": 0.03}],
        "books": {M: {"bids": [[52.0, 23.82], [46.0, 18.0]], "asks": [[55.0, 23.6], [60.0, 25.0]],
                      "read_at": iso(T0 - timedelta(seconds=book_age))}},
        "ref_prices": {"deribit": {"yes_prob": 0.52, "market": "BTC-18DEC26-60000-C", "read_at": iso(T0 - timedelta(seconds=ref_age))},
                       "price_model:HBAR": {"yes_prob": 0.4, "market": "hbar", "read_at": iso(T0 - timedelta(seconds=ref_age))}},
    }
    s.update(over)
    return s


def make(st: Any, clock: Clock | None = None) -> LiveMarket:
    return LiveMarket(st if callable(st) else (lambda: st), clock=clock or Clock())


def test_book_depth_and_read_age_from_status() -> None:
    out = make(status()).snapshot(MarketId(M))
    assert out["market"] == M
    assert out["book"]["bids"] == [[52.0, 23.82], [46.0, 18.0]]
    assert out["book"]["asks"] == [[55.0, 23.6], [60.0, 25.0]]
    assert out["book"]["source"] == {"name": "Prism order book", "state": "ok", "read_age_s": 4.0, "label": "read 4 s ago"}


def test_refs_are_the_reference_yes_probability_in_cents_with_an_honest_name() -> None:
    out = make(status()).snapshot(MarketId(M))
    byname = {r["name"]: r for r in out["refs"]}
    d = byname["Deribit (options)"]
    assert (d["yes_cents"], d["state"], d["read_age_s"], d["label"]) == (52.0, "ok", 8.0, "read 8 s ago")
    assert byname["HBAR price model"]["yes_cents"] == 40.0


def test_old_read_is_stale_with_its_age_and_keeps_the_value() -> None:
    assert STALE_S == 30.0  # three ticks of the default 10 s tick, as the dashboard's own /status stale limit [I]
    out = make(status(book_age=42, ref_age=31)).snapshot(MarketId(M))
    src = out["book"]["source"]
    assert (src["state"], src["read_age_s"], src["label"]) == ("stale", 42.0, "stale, last read 42 s ago")
    assert out["book"]["bids"][0] == [52.0, 23.82]  # the held read, never a made-up value
    assert all(r["state"] == "stale" for r in out["refs"])
    assert make(status(book_age=30)).snapshot(MarketId(M))["book"]["source"]["state"] == "ok"  # strict "older than"


def test_the_age_grows_with_our_clock_when_the_agent_stops() -> None:
    clock = Clock()
    lm = make(status(book_age=4), clock)
    clock.tick(40)
    assert lm.snapshot(MarketId(M))["book"]["source"]["read_age_s"] == 44.0


def test_a_market_without_a_book_in_status_shows_none_and_no_depth() -> None:
    out = make(status(books={})).snapshot(MarketId(M))
    assert out["book"]["source"]["state"] == "none"
    assert out["book"]["bids"] == [] and out["book"]["asks"] == []


@pytest.mark.parametrize("bad", [{M: "x"}, {M: {"bids": "x", "asks": [], "read_at": "nope"}}, {M: {"bids": [[1]], "asks": [], "read_at": iso(T0)}},
                                 "junk", None])
def test_a_malformed_status_never_raises(bad: Any) -> None:
    out = make(status(books=bad, ref_prices=bad)).snapshot(MarketId(M))
    assert out["book"]["bids"] == [] and out["refs"] == []
    assert out["book"]["source"]["state"] in ("none", "stale", "ok")


def test_fair_comes_from_status_never_recomputed() -> None:
    out = make(status()).snapshot(MarketId(M))
    assert out["fair"] == {"fair": 0.61, "u": 0.03, "status_at": iso(T0)}
    out = make(status(markets=[{"market": M, "fair": None, "u": None}])).snapshot(MarketId(M))
    assert out["fair"]["fair"] is None


@pytest.mark.parametrize("st", [None, {"state": "starting"}, {"at": iso(T0), "markets": []}, {"markets": "x"}])
def test_unknown_market_or_no_status_raises_unknown(st: Any) -> None:
    with pytest.raises(UnknownLiveMarket):
        make(st).snapshot(MarketId(M))


def _app(lm: LiveMarket | None) -> TestClient:
    p, _ = load_policy(str(PAPER_POLICY))
    return TestClient(make_app(p, "unused.jsonl", live=lm))


def test_route_200_for_a_listed_market_404_for_an_unlisted_one_and_without_the_layer() -> None:
    c = _app(make(status()))
    r = c.get(f"/live/{M}")
    assert r.status_code == 200 and r.json()["book"]["source"]["state"] in ("ok", "stale")
    assert c.get("/live/not-an-open-market").status_code == 404
    assert _app(None).get(f"/live/{M}").status_code == 404


def test_two_visitors_read_the_same_status_and_no_outward_call_exists() -> None:
    calls = []
    def st() -> dict[str, Any]:
        calls.append(1)
        return status()
    c = _app(make(st))
    assert c.get(f"/live/{M}").json()["book"] == c.get(f"/live/{M}").json()["book"]


# --- the web role reads nothing outward ---------------------------------------------------------------------------

def test_livemarket_imports_no_http_client_and_no_other_mercatrix_module_than_domain() -> None:
    import ast

    src = (REPO_ROOT / "src" / "mercatrix" / "livemarket.py").read_text()
    names: set[str] = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
    assert {n for n in names if n.startswith("mercatrix")} <= {"mercatrix.domain"}, names
    assert not {n for n in names if n.split(".")[0] in ("httpx", "requests", "urllib", "socket", "aiohttp", "http")}, names
    assert not re.findall(r"https?://", src)


def test_web_with_the_live_layer_loads_no_signer_executor_or_order_module() -> None:
    code = (
        "import sys, mercatrix.web, mercatrix.livemarket\n"
        "bad = sorted(m for m in sys.modules if (m.startswith('mercatrix.') and m.split('.')[1] in "
        "('executor','ops','agent','ledger','risk')) or m.endswith('prism_orders') or m.endswith('signer') "
        "or m.endswith('venue.chain') or m.endswith('prism_sig') or m.endswith('prism_order_wire') "
        "or m.split('.')[0] == 'hiero_sdk_python')\n"
        "print(','.join(bad))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=REPO_ROOT,
                         env={"PYTHONPATH": str(REPO_ROOT / "src"), "PATH": ""}, check=True)
    assert out.stdout.strip() == ""


# --- one shared parsed status for 1 s (many visitors, one Store read) ---------------------------------------------

def test_two_calls_inside_one_second_read_the_store_once_and_a_later_call_reads_again() -> None:
    clock, reads = Clock(), []

    def st() -> dict[str, Any]:
        reads.append(1)
        return status()

    lm = make(st, clock)
    lm.snapshot(MarketId(M))
    clock.tick(0.9)
    lm.snapshot(MarketId(M))
    assert len(reads) == 1
    clock.tick(0.2)  # 1.1 s after the read
    lm.snapshot(MarketId(M))
    assert len(reads) == 2


def test_the_cached_status_still_ages_with_our_clock_and_an_unknown_market_is_not_cached_as_known() -> None:
    clock = Clock()
    lm = make(status(book_age=4), clock)
    clock.tick(0.5)
    assert lm.snapshot(MarketId(M))["book"]["source"]["read_age_s"] == 4.5
    with pytest.raises(UnknownLiveMarket):
        lm.snapshot(MarketId("other"))


def test_a_failed_status_read_is_not_cached() -> None:
    clock, n = Clock(), []

    def st() -> dict[str, Any] | None:
        n.append(1)
        return None if len(n) == 1 else status()

    lm = make(st, clock)
    with pytest.raises(UnknownLiveMarket):
        lm.snapshot(MarketId(M))
    assert lm.snapshot(MarketId(M))["market"] == M  # the next call reads again at once
