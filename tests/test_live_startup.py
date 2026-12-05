"""R123 LIVE startup login, R27 startup cancel-all through Agent.startup, R13 records through Agent.tick, and the
make_venue wiring for both modes (PAPER never leaves the process; LIVE refuses every order until ticket 03w)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from conftest import LIVE_POLICY, PAPER_POLICY
from test_tick import NOW, ApproveAll, Proceed, QuoteStrategy, _build, _records
from venue_fakes import M, clients, fake_with_market, order, real_clients
from walking_feeds import use_recorded_feeds

from mercatrix import review as review_mod
from mercatrix.domain import Micros, Shares, StateChange
from mercatrix.executor import Executor
from mercatrix.policy import load_policy
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.venue import make_venue
from mercatrix.venue import prism_wire as w
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_orders import OrderNotSent
from mercatrix.venue.prism_read import MarketCache, StubPrismRead
from mercatrix.walking_path import WALKING_MARKET


def _rt(tmp_path: Path, mode: str) -> RuntimeConfig:
    return RuntimeConfig(
        role="agent", mode=mode, policy_path=str(LIVE_POLICY if mode == "LIVE" else PAPER_POLICY),  # type: ignore[arg-type]
        store_path=str(tmp_path / "s.db"), jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="mainnet",
        account_id="0.0.1001", evm_address="0x" + "1" * 40, hcs_topic_id="0.0.11735488" if mode == "LIVE" else None,
        mirror_base_url="https://mirror.invalid", cors_origin=None,
    )


def _agent_on(fake: FakePrism, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live: bool):  # type: ignore[no-untyped-def]
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    if live:
        ag.policy = dataclasses.replace(ag.policy, mode="LIVE")
    read, orders = real_clients(fake) if live else clients(fake)  # LIVE: the place needs a login first
    ag.read = MarketCache(read, ag.policy.metadata_refresh)  # type: ignore[assignment]
    t = [NOW]
    ag.ex = Executor(orders, ag.read, ag.ledger, ag.policy, stop_requested=lambda: False, clock=lambda: t[0],
                     sleep=lambda s: t.__setitem__(0, t[0] + timedelta(seconds=s)))  # no real waits
    return ag, orders


def test_live_startup_logs_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R123: FakePrism answers 401 before login and OK after; startup logs in before it sends any order (the
    cancel-all of a previous run's order comes after the login)."""
    fake = FakePrism(upstream=StubPrismRead())
    _, prev = clients(fake)
    left_over = prev.new_intent_id(NOW - timedelta(hours=1))
    prev.place(left_over, WALKING_MARKET, "BUY_YES", Micros(100_000), Shares(10_000_000))
    fake.require_login = True
    fake.requests.clear()
    ag, orders = _agent_on(fake, tmp_path, monkeypatch, live=True)

    with pytest.raises(OrderNotSent, match="login"):  # no JWT yet: refused before any request (R123)
        orders.place(orders.new_intent_id(NOW), WALKING_MARKET, "BUY_YES", Micros(100_000), Shares(1))
    assert fake.requests == []
    fake.requests.clear()
    ag.startup()
    login_done = fake.requests.index(w.VERIFY_CHALLENGE)
    order_calls = [k for k, p in enumerate(fake.requests) if p in (w.CREATE_INTENT, w.CANCEL_INTENT)]
    assert fake.requests[0] == w.GET_CHALLENGE and order_calls and min(order_calls) > login_done
    assert fake.state(left_over) == "CANCELED"
    after = orders.place(orders.new_intent_id(NOW), WALKING_MARKET, "BUY_YES", Micros(100_000), Shares(1))
    assert after.status == "ACCEPTED"


def test_paper_startup_does_not_log_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    fake = FakePrism(upstream=StubPrismRead())
    ag, orders = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    assert w.GET_CHALLENGE not in fake.requests and not orders.logged_in
    assert [r["k"] for r in _records(tmp_path)] == ["config"]


def test_startup_halts_on_resting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R27: an own order the venue never removes -> HALT `resting_after_cancel_all` after the timeout, recorded."""
    fake = FakePrism(upstream=StubPrismRead())
    _, prev = clients(fake)
    stuck = prev.new_intent_id(NOW - timedelta(hours=1))
    prev.place(stuck, WALKING_MARKET, "BUY_YES", Micros(100_000), Shares(10_000_000))
    fake.never_remove.add(stuck)
    ag, _ = _agent_on(fake, tmp_path, monkeypatch, live=False)
    halts: list[str] = []
    real = ag.risk.halt

    def spy(cause: str, detail: str) -> StateChange:
        halts.append(cause)
        return real(cause, detail)  # type: ignore[arg-type]

    monkeypatch.setattr(ag.risk, "halt", spy)
    ag.startup()
    assert halts == ["resting_after_cancel_all"]
    recs = _records(tmp_path)
    assert [r["k"] for r in recs] == ["config", "state"] and recs[1]["cz"] == "resting_after_cancel_all"
    assert (ag.ex.clock() - NOW).total_seconds() <= ag.policy.cancel_all_timeout_s + 2


def test_tick_records_one_sided(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R13 through Agent.tick: a would_cross ask is held, the bid rests, the record says one-sided with code."""
    fake = FakePrism(upstream=StubPrismRead())
    fake.seed(WALKING_MARKET, [order("foreign-bid", "BUY_YES", 40_000, owner="0.0.777")])  # 4c bid: our 4c ask
    ag, _ = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()  # bid 1c, ask 4c, USD 1
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    ag.tick(NOW)
    assert [(p.side, p.limit_yes_price) for p in fake.places] == [(w.WIRE_SIDE_YES, 10_000)]
    assert fake.crossed == []
    rec = _records(tmp_path)[-1]
    assert (rec["k"], rec["code"], rec["b"]) == ("quote", "one_sided_would_cross", 1.0)
    assert "a" not in rec


# --- make_venue ---------------------------------------------------------------------------------


def _ecdsa_secrets() -> Secrets:
    from hiero_sdk_python import PrivateKey

    return Secrets(role="agent", hedera_operator_key=PrivateKey.generate_ecdsa().to_string_der())  # throwaway


def test_live_venue_uses_the_real_wire(tmp_path: Path, no_network: None) -> None:
    """LIVE make_venue: login, then a place, through the real wire and signer onto FakePrism; the place carries
    a signature field. Without a login a place is refused before any request."""
    fake = FakePrism(account_id="0.0.1001", require_login=True)
    p, _ = load_policy(str(LIVE_POLICY))
    secrets = _ecdsa_secrets()
    rt = _rt(tmp_path, "LIVE")
    rt = dataclasses.replace(rt, evm_address="0x" + _addr(secrets))
    _, orders, _, signer, _ = make_venue(p, rt, secrets, transport=httpx.MockTransport(fake),
                                          mirror_transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    orders.login()
    i = orders.new_intent_id(NOW)
    assert orders.place(i, M, "BUY_YES", Micros(400_000), Shares(2_500_000)).status == "ACCEPTED"
    r = fake.place_requests[0]
    assert r.signature and r.public_key == signer.prism_identity()[0] and r.verifying_contract.endswith("a6f747")

    seen: list[str] = []
    t = httpx.MockTransport(lambda req: seen.append(req.url.path) or httpx.Response(500))
    _, bare, *_ = make_venue(p, rt, Secrets(role="agent"), transport=t, mirror_transport=t)
    with pytest.raises(OrderNotSent, match="login"):
        bare.place(i, M, "BUY_YES", Micros(1), Shares(1))
    assert seen == []


def _addr(secrets: Secrets) -> str:
    from hiero_sdk_python import PrivateKey

    assert secrets.hedera_operator_key
    return PrivateKey.from_string_der(secrets.hedera_operator_key).public_key().to_evm_address().to_string() \
        .removeprefix("0x")


def test_live_agent_start_stops_at_a_failed_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  no_network: None) -> None:
    """R123: a LIVE start whose login fails raises before the config record and before any order request."""
    fake = fake_with_market()
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.policy = dataclasses.replace(ag.policy, mode="LIVE")
    seen: list[str] = []
    t = httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(500))
    p, _ = load_policy(str(LIVE_POLICY))
    read, orders, *_ = make_venue(p, _rt(tmp_path, "LIVE"), _ecdsa_secrets(), transport=t, mirror_transport=t)
    ag.ex = Executor(orders, read, ag.ledger, ag.policy, stop_requested=lambda: False)
    with pytest.raises(OrderNotSent):
        ag.startup()
    assert seen == [w.GET_CHALLENGE] and _records(tmp_path) == [] and fake.requests == []
