"""Q-03-6, Q-06-2: PAPER = live Prism READS (allowlisted methods only) + FakePrism ORDERS. MockTransport only."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY

from mercatrix.domain import Micros, Shares
from mercatrix.policy import load_policy
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue import make_venue
from mercatrix.venue.fake import FakeChain, FakePrism
from mercatrix.venue.prism_read import PaperReadRefused, ReadOnlyTransport, StubPrismRead
from mercatrix.walking_path import WALKING_MARKET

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


@pytest.mark.parametrize("path", [
    "/clob.ClobPublic/GetBook", "/api.ApiServicePublic/GetMarkets", "/api.ApiServicePublic/GetMarketById",
    "/api.ApiServicePublic/GetUserPortfolio",
])
def test_paper_venue_never_leaves_the_process(path: str) -> None:
    """Q-06-2 guard (replaces the old no-network guard): an allowlist of read methods; any other method is
    refused before a request reaches the inner transport."""
    seen: list[str] = []
    t = ReadOnlyTransport(httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(200)))
    t.handle_request(httpx.Request("POST", "https://prism.market" + path))
    assert seen == [path]


@pytest.mark.parametrize("path", [
    "/api.ApiServicePublic/CreatePredictionIntent", "/api.ApiServicePublic/CancelPredictionIntent",
    "/api.ApiServicePublic/GetChallenge", "/api.ApiServicePublic/VerifyChallenge", "/api.ApiServicePublic/GetBookX",
    "/api.ApiServicePublic/GetBook", "/other.Service/GetBook", "/", "/clob.ClobPublic/GetBook/extra",
])
def test_paper_read_transport_refuses_every_other_path(path: str) -> None:
    seen: list[str] = []
    t = ReadOnlyTransport(httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(200)))
    with pytest.raises(PaperReadRefused):
        t.handle_request(httpx.Request("POST", "https://prism.market" + path))
    assert seen == []


def test_paper_venue_builds_no_chain_client_and_reads_no_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           no_network: None) -> None:
    """PAPER never builds the Hedera client, never reads the key and never signs. (A sys.modules check cannot
    work: signer.py and fake.py import the SDK at module level; both are lane 1 files.)"""
    from mercatrix.venue import chain as chain_mod
    from mercatrix.venue.signer import AllowlistSigner

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("PAPER touched the chain client or the key")

    monkeypatch.setattr(chain_mod.HieroChain, "__init__", boom)
    monkeypatch.setattr(AllowlistSigner, "_private_key", boom)
    monkeypatch.setattr(AllowlistSigner, "sign", boom)
    p, _ = load_policy(str(PAPER_POLICY))
    make_venue(p, _rt(tmp_path), Secrets(role="agent"), transport=httpx.MockTransport(lambda r: httpx.Response(500)))
