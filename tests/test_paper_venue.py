"""Q-03-6, Q-06-2: PAPER = live Prism READS (allowlisted methods only) + FakePrism ORDERS. MockTransport only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY
from walking_feeds import use_recorded_feeds

from mercatrix.domain import BookOrder, IntentId, Micros, Shares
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
    from mercatrix.venue.fake import FakeOrderWire
    from mercatrix.venue.prism_order_wire import decode_place_request
    from mercatrix.venue.prism_wire import PlaceFields

    assert isinstance(orders.wire, FakeOrderWire)  # type: ignore[attr-defined]
    sent = decode_place_request(orders.wire.place_request(  # type: ignore[attr-defined]
        PlaceFields("t", m.market, 0, 0, 100_000, 10_000_000, "0.0.1001", "1" * 40, "mainnet")))
    assert sent.signature == "" and sent.public_key == ""  # PAPER has no key: nothing is signed
    assert live.places == [] and not any("Intent" in q for q in live.requests)  # nothing reached the read side
    # Q-06-4 overlay: our own order shows in the book read next to the live rows, and live saw no portfolio read
    assert [o.intent for o in read.get_book(m.market).orders] == [r.intent]
    assert read.get_portfolio(_rt(tmp_path).evm_address or "").open_intents[0].intent == r.intent
    assert not any(q.endswith("GetUserPortfolio") for q in live.requests)
    assert isinstance(chain, FakeChain)


@pytest.mark.parametrize("path", [
    "/clob.ClobPublic/GetBook", "/api.ApiServicePublic/GetMarkets", "/api.ApiServicePublic/GetUserPortfolio",
])
def test_paper_venue_never_leaves_the_process(path: str) -> None:
    """Q-06-2 guard (replaces the old no-network guard): an allowlist of read methods; any other method is
    refused before a request reaches the inner transport."""
    seen: list[str] = []
    t = ReadOnlyTransport(httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(200)))
    t.handle_request(httpx.Request("POST", "https://prism.market" + path))
    assert seen == [path]


@pytest.mark.parametrize("path", [
    "/api.ApiServicePublic/GetMarketById",  # [H] its service is unknown: not allowed until recorded (gate 06 F7)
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


# --- F1: the allowlist is wired into make_venue ------------------------------------------------------------


@pytest.mark.parametrize("with_transport", [True, False])
def test_make_venue_paper_read_client_is_allowlisted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      with_transport: bool, no_network: None) -> None:
    """Gate 06 F1: a mutant that drops ReadOnlyTransport from make_venue must fail. The read client that make_venue
    builds refuses an order path before the inner transport sees it."""
    from mercatrix import venue as venue_mod
    from mercatrix.venue import prism_wire as w

    seen: list[str] = []
    inner = httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(200))
    p, _ = load_policy(str(PAPER_POLICY))
    if with_transport:
        read, *_ = make_venue(p, _rt(tmp_path), Secrets(role="agent"), transport=inner)
    else:
        monkeypatch.setattr(venue_mod, "PAPER_READ_TRANSPORT", lambda: inner)
        read, *_ = make_venue(p, _rt(tmp_path), Secrets(role="agent"))
    http = read.inner.live._http  # type: ignore[attr-defined]
    for path in (w.CREATE_INTENT, w.CANCEL_INTENT, w.GET_CHALLENGE, w.VERIFY_CHALLENGE):
        with pytest.raises(PaperReadRefused):
            http.post(path, content=b"")
    assert seen == []


# --- F3: PAPER holds no key --------------------------------------------------------------------------------


def test_paper_loads_no_key_even_when_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    from mercatrix.secrets import load_secrets
    from mercatrix.venue.signer import SignRefused

    monkeypatch.setenv("HEDERA_OPERATOR_KEY", "0x" + "11" * 32)
    for role in ("agent", "kit"):
        assert load_secrets(role, "PAPER").hedera_operator_key is None  # type: ignore[arg-type]
    p, _ = load_policy(str(PAPER_POLICY))
    _, _, _, signer, _ = make_venue(p, _rt(tmp_path), load_secrets("agent", "PAPER"),
                                    transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(SignRefused):
        signer.public_key()


# --- Q-06-4: the PAPER venue is an overlay -----------------------------------------------------------------

LIVE_FOREIGN = [
    BookOrder(IntentId("live-bid"), "0.0.777", "BUY_YES", Micros(5_000), Shares(10_000_000), Shares(0),
              Shares(10_000_000), None),
    BookOrder(IntentId("live-ask"), "0.0.778", "BUY_NO", Micros(100_000), Shares(10_000_000), Shares(0),
              Shares(10_000_000), None),
]


def _paper_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live: FakePrism):  # type: ignore[no-untyped-def]
    from test_tick import ApproveAll, Proceed, QuoteStrategy, _build

    from mercatrix import review as review_mod
    from mercatrix import venue as venue_mod

    use_recorded_feeds(monkeypatch)
    monkeypatch.setattr(venue_mod, "PAPER_READ_TRANSPORT", lambda: httpx.MockTransport(live))
    ag = _build(tmp_path)
    ag.ex.stop_requested = lambda: False  # until ticket 4a the executor blocks every place (fail closed)
    ag.strategy = QuoteStrategy()  # bid 1c, ask 4c, USD 1
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    return ag


def _states(tmp_path: Path) -> list[dict[str, object]]:
    from test_tick import _records

    return [r for r in _records(tmp_path) if r["k"] == "state"]


def test_paper_overlay_no_reconcile_halt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Q-06-4: 20 ticks with resting paper orders over a live-book fixture: no HALT, the orders stay OPEN."""
    from test_tick import NOW as T0

    live = FakePrism(upstream=StubPrismRead())
    live.seed(WALKING_MARKET, list(LIVE_FOREIGN))
    ag = _paper_agent(tmp_path, monkeypatch, live)
    ag.startup()
    for i in range(20):
        ag.tick(T0 + timedelta(seconds=i * ag.policy.tick_s))
    assert [s for s in _states(tmp_path) if s.get("cz") == "reconcile_mismatch"] == []
    assert not [e for e in ag.store.events("state_change") if "HALT" in str(e.data)]
    open_orders = [o for o in ag.ledger.view().orders if o.state.name in ("OPEN", "PARTIAL")]
    assert len(open_orders) >= 1
    assert live.places == [] and live.cancels == []  # the live side saw no order traffic


def test_paper_would_cross_uses_live_book(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Q-06-4: our 4c ask would touch a live 40c bid: held (one-sided), checked against the LIVE book."""
    from test_tick import NOW as T0
    from test_tick import _records

    live = FakePrism(upstream=StubPrismRead())
    live.seed(WALKING_MARKET, [BookOrder(IntentId("live-bid"), "0.0.777", "BUY_YES", Micros(400_000),
                                         Shares(10_000_000), Shares(0), Shares(10_000_000), None)])
    ag = _paper_agent(tmp_path, monkeypatch, live)
    ag.startup()
    ag.tick(T0)
    rec = _records(tmp_path)[-1]
    assert (rec["k"], rec["code"]) == ("quote", "one_sided_would_cross")
    sides = [o.side for o in ag.ledger.view().orders]
    assert sides == ["BUY_YES"]


def test_paper_start_ignores_live_account_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                no_network: None) -> None:
    """Q-06-4: real resting orders and positions on the live side give no HALT, no cancel and no live offset."""
    from test_tick import NOW as T0
    from venue_fakes import clients

    live = FakePrism(upstream=StubPrismRead())
    _, live_orders = clients(live)
    live_orders.place(live_orders.new_intent_id(T0), WALKING_MARKET, "BUY_YES", Micros(100_000), Shares(10_000_000))
    live.positions[WALKING_MARKET] = (7_000_000, 0)
    live.requests.clear()
    ag = _paper_agent(tmp_path, monkeypatch, live)
    ag.startup()
    ag.tick(T0)
    assert _states(tmp_path) == []  # no HALT, no state change at all
    assert all(e.data.get("offsets") == [] for e in ag.store.events("position_offset"))
    assert live.cancels == []
    assert not any(q.endswith("GetUserPortfolio") for q in live.requests)  # no live read of the account
