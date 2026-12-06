"""R115: `ops approve` (B4) and `ops canary` (B6) against FakeChain and FakePrism only. No real endpoint, no real
key: the signer key is made in the test."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import LIVE_POLICY, PAPER_POLICY
from test_live_startup import _rt
from venue_fakes import NOW, M, clients, fake_with_market, order, throwaway_signer

from mercatrix import ops
from mercatrix.domain import Usd
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.venue import prism_wire as w
from mercatrix.venue.fake import FakeChain
from mercatrix.venue.prism_orders import OrderNotSent


def _chain() -> FakeChain:
    return FakeChain(signer=throwaway_signer())  # every approve passes the real AllowlistSigner on a real body


def test_ops_approve_caps_amount(tmp_path: Path) -> None:
    """5 -> refused (no transaction); 4 -> one approve on FakeChain, through the signer."""
    p, _ = load_policy(str(LIVE_POLICY))
    chain = _chain()
    lines: list[str] = []
    with pytest.raises(ops.OpsRefused, match="more than the capital cap"):
        ops.ops_approve(_rt(tmp_path, "LIVE"), p, Secrets(role="kit"), Usd(5.0), True, chain=chain, out=lines.append)
    assert chain.approves == [] and lines == []
    r = ops.ops_approve(_rt(tmp_path, "LIVE"), p, Secrets(role="kit"), Usd(4.0), True, chain=chain,
                        out=lines.append)
    assert r.status == "SUCCESS" and chain.approves == [Usd(4.0)] and chain.allowance == 4.0
    assert lines == [f"approve SUCCESS tx {r.tx}", f"https://hashscan.io/mainnet/transaction/{r.tx}"]


def test_ops_approve_needs_yes_and_exact_cap(tmp_path: Path) -> None:
    p, _ = load_policy(str(LIVE_POLICY))
    chain = _chain()
    with pytest.raises(ops.OpsRefused, match="--yes"):
        ops.ops_approve(_rt(tmp_path, "LIVE"), p, Secrets(role="kit"), Usd(4.0), False, chain=chain)
    with pytest.raises(ops.OpsRefused, match="positive"):
        ops.ops_approve(_rt(tmp_path, "LIVE"), p, Secrets(role="kit"), Usd(0.0), True, chain=chain)
    r = ops.ops_approve(_rt(tmp_path, "LIVE"), p, Secrets(role="kit"), Usd(3.0), True, chain=chain, out=lambda s: None)
    assert r.status == "FAILED" and chain.approves == []  # the signer signs the cap only (R9)


def test_ops_canary_places_then_cancels(tmp_path: Path, no_network: None) -> None:
    """FakePrism: login, one place at least 2 ticks below the best bid, then one cancel; output = ids and links."""
    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market(require_login=True)
    fake.seed(M, [order("seed-bid", "BUY_YES", 520_000), order("seed-ask", "BUY_NO", 60_000)])  # 52c / 94c
    read, orders = clients(fake, throwaway_signer())
    lines: list[str] = []
    intent, r = ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders,
                               out=lines.append, now=NOW)
    assert r.status == "SUCCESS"
    assert fake.requests[:2] == [w.GET_CHALLENGE, w.VERIFY_CHALLENGE]
    assert [(f.side, f.limit_yes_price) for f in fake.places] == [(w.WIRE_SIDE_YES, 500_000)]  # 52c - 2 ticks
    assert fake.places[0].qty_shares == 2_000_000 and fake.places[0].tx_id == intent  # USD 1 at 50c
    assert fake.cancels == [intent] and fake.crossed == []
    assert lines == [f"place ACCEPTED intent {intent}", f"cancel ACCEPTED intent {intent}",
                     f"https://prism.market/market/{M}"]
    assert fake.jwt is not None and all(fake.jwt not in s for s in lines)


def test_ops_canary_live_login_failure_sends_no_order(tmp_path: Path, no_network: None) -> None:
    """LIVE make_venue: a failed login stops the canary before any order request."""
    import httpx
    from hiero_sdk_python import PrivateKey

    from mercatrix.venue import make_venue

    seen: list[str] = []
    t = httpx.MockTransport(lambda r: seen.append(r.url.path) or httpx.Response(500))
    p, _ = load_policy(str(LIVE_POLICY))
    secrets = Secrets(role="kit", hedera_operator_key=PrivateKey.generate_ecdsa().to_string_der())  # throwaway
    read, orders, *_ = make_venue(p, _rt(tmp_path, "LIVE"), secrets, transport=t, mirror_transport=t)
    with pytest.raises(OrderNotSent):
        ops.ops_canary(_rt(tmp_path, "LIVE"), p, secrets, M, True, read=read, orders=orders)
    assert seen == [w.GET_CHALLENGE]


def test_ops_canary_cancels_on_chain_then_off_chain(tmp_path: Path, no_network: None) -> None:
    """R115 with the real encoder and a chain: the canary place carries a signature; the cancel is the on-chain
    cancelAuthorization first, then the off-chain request."""
    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    fake.seed(M, [order("01a21f85-7676-7505-957a-962e3c1ac61c", "BUY_YES", 520_000)])
    signer = throwaway_signer()
    chain = FakeChain(signer=signer, account_id="0.0.1001")
    read, orders = clients(fake, signer, chain=chain)
    intent, r = ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders,
                               out=lambda s: None, now=NOW)
    assert r.status == "SUCCESS" and fake.place_requests[0].signature and fake.cancel_requests[0].signature
    assert chain.cancelled == [intent] and fake.cancels == [intent]


def test_ops_canary_needs_yes_and_a_bid(tmp_path: Path, no_network: None) -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    read, orders = clients(fake)
    with pytest.raises(ops.OpsRefused, match="--yes"):
        ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, False, read=read, orders=orders)
    with pytest.raises(ops.OpsRefused, match="no bid"):
        ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders)
    assert fake.places == []


def test_ops_cli_refuses_without_env(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in ("POLICY_PATH", "STORE_PATH", "JSONL_PATH", "HEDERA_NETWORK", "MIRROR_BASE_URL",
                 "HEDERA_ACCOUNT_ID", "EVM_ADDRESS", "HEDERA_OPERATOR_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert ops.main(["approve", "--usd", "4", "--yes"]) == 2
    assert "refused" in capsys.readouterr().err


def _canary_with(fake, chain, tmp_path):  # type: ignore[no-untyped-def]
    p, _ = load_policy(str(PAPER_POLICY))
    fake.seed(M, [order("01a21f85-7676-7505-957a-962e3c1ac61c", "BUY_YES", 520_000)])
    signer = throwaway_signer()
    read, orders = clients(fake, signer, chain=chain)
    lines: list[str] = []
    intent, r = ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders,
                               out=lines.append, now=NOW)
    return intent, r, lines


def test_ops_canary_prints_step2_reason_and_step1_tx(tmp_path: Path, no_network: None) -> None:
    """Ticket 28: step 2 answers grpc-status 2 with a message; the canary prints that reason and the step-1 tx id."""
    fake = fake_with_market()
    fake.cancel_error = (2, "mirror not ready")
    chain = FakeChain(signer=throwaway_signer(), account_id="0.0.1001")
    intent, r, lines = _canary_with(fake, chain, tmp_path)
    assert r.status == "UNKNOWN"
    text = "\n".join(lines)
    assert f"cancel UNKNOWN intent {intent}" in text
    assert "cancel reason: http=200 grpc-status=2 grpc-message=mirror not ready" in text
    assert "cancel step 1 tx: 0.0." in text


def test_ops_canary_prints_step1_failure_reason(tmp_path: Path, no_network: None) -> None:
    fake = fake_with_market()
    chain = FakeChain(signer=throwaway_signer(), account_id="0.0.1001")
    chain.fail_writes = True
    _, r, lines = _canary_with(fake, chain, tmp_path)
    text = "\n".join(lines)
    assert r.status == "UNKNOWN" and "cancel reason: chain step 1 FAILED" in text
    assert "cancel step 1 tx" not in text and fake.cancels == []


def test_ops_canary_clean_cancel_prints_no_reason(tmp_path: Path, no_network: None) -> None:
    fake = fake_with_market()
    chain = FakeChain(signer=throwaway_signer(), account_id="0.0.1001")
    _, r, lines = _canary_with(fake, chain, tmp_path)
    text = "\n".join(lines)
    assert r.status == "SUCCESS" and "cancel reason" not in text and "cancel step 1 tx: 0.0." in text
