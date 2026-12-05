"""Q-03-6, Q-06-2: PAPER = live Prism READS (allowlisted methods only) + FakePrism ORDERS. MockTransport only."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY, REPO_ROOT

from mercatrix.domain import Micros, Shares
from mercatrix.policy import load_policy
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue import make_venue
from mercatrix.venue.fake import FakeChain, FakePrism
from mercatrix.venue.prism_read import PaperReadRefused, ReadOnlyTransport, StubPrismRead
from mercatrix.walking_path import WALKING_MARKET

from datetime import UTC, datetime

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _rt(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1234",
        evm_address="0x" + "ab" * 20, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )


def test_paper_venue_reads_real_reader_orders_fake(tmp_path: Path, no_network: None) -> None:
    """Reads go through the read transport (the stand-in for live Prism); orders go to FakePrism, never there."""
    live = FakePrism(upstream=StubPrismRead())  # stands for the live Prism host
    p, _ = load_policy(str(PAPER_POLICY))
    read, orders, chain, _s, _t = make_venue(p, _rt(tmp_path), Secrets(role="agent"), transport=httpx.MockTransport(live))
    (m,) = read.get_markets()
    assert m.market == WALKING_MARKET
    assert live.requests and all(r.endswith(("GetMarkets",)) for r in live.requests)
    r = orders.place(orders.new_intent_id(NOW), m.market, "BUY_YES", Micros(100_000), Shares(10_000_000))
    assert r.status == "ACCEPTED"  # the order-side FakePrism
    assert live.places == [] and not any("Intent" in q for q in live.requests)  # nothing reached the read side
    assert [o.intent for o in read.get_book(m.market).orders] == []  # the read side never saw the fake order
    assert isinstance(chain, FakeChain)


@pytest.mark.parametrize("method", ["GetBook", "GetMarkets", "GetMarketById", "GetUserPortfolio"])
def test_paper_venue_never_leaves_the_process(method: str) -> None:
    """Q-06-2 guard (replaces the old no-network guard): an allowlist of read methods; any other method is
    refused before a request reaches the inner transport."""
    seen: list[str] = []
    t = ReadOnlyTransport(httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(200)))
    t.handle_request(httpx.Request("POST", f"https://prism.market/api.ApiServicePublic/{method}"))
    assert seen == [f"/api.ApiServicePublic/{method}"]


@pytest.mark.parametrize("path", [
    "/api.ApiServicePublic/CreatePredictionIntent", "/api.ApiServicePublic/CancelPredictionIntent",
    "/api.ApiServicePublic/GetChallenge", "/api.ApiServicePublic/VerifyChallenge", "/api.ApiServicePublic/GetBookX",
    "/other.Service/GetBook", "/", "/api.ApiServicePublic/GetBook/extra",
])
def test_paper_read_transport_refuses_every_other_path(path: str) -> None:
    seen: list[str] = []
    t = ReadOnlyTransport(httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(200)))
    with pytest.raises(PaperReadRefused):
        t.handle_request(httpx.Request("POST", "https://prism.market" + path))
    assert seen == []


def test_paper_venue_loads_no_chain_client_and_no_key() -> None:
    """PAPER never builds the Hedera client or reads the key env (checked in a fresh process)."""
    code = (
        "import os, sys, httpx\n"
        "os.environ.pop('HEDERA_OPERATOR_KEY', None)\n"
        "from mercatrix.policy import load_policy\n"
        "from mercatrix.runtime import RuntimeConfig\n"
        "from mercatrix.secrets import Secrets\n"
        "from mercatrix.venue import make_venue\n"
        f"p,_ = load_policy({str(PAPER_POLICY)!r})\n"
        "rt = RuntimeConfig(role='agent', mode='PAPER', policy_path='x', store_path='s', jsonl_path='j',\n"
        "  hedera_network='testnet', account_id='0.0.1', evm_address='0x'+'0'*40, hcs_topic_id=None,\n"
        "  mirror_base_url='https://m.invalid', cors_origin=None)\n"
        "make_venue(p, rt, Secrets(role='agent'), transport=httpx.MockTransport(lambda r: httpx.Response(500)))\n"
        "bad = [m for m in ('mercatrix.venue.chain', 'hiero_sdk_python.client.client') if m in sys.modules]\n"
        "print('LOADED', bad)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], env={"PYTHONPATH": str(REPO_ROOT / "src")},
                         capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    assert "LOADED []" in out.stdout, out.stdout
