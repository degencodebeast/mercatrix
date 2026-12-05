"""Gate 03 fix round 2: M-a (the normal fail path never lets a cancel error escape), L-a (gas and fee caps per
kind), L-b (the signer is always bound to our account), L-c (an interrupt during place cancels the in-flight leg),
and a queued HALT blocks later places in the same tick."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from hiero_sdk_python import PrivateKey
from hiero_sdk_python.hapi.services import basic_types_pb2 as bt
from hiero_sdk_python.hapi.services import transaction_pb2
from test_executor import quote, rig
from venue_fakes import ALLOW, NOW, OWN_ACCOUNT

from mercatrix.domain import IntentId, Usd
from mercatrix.secrets import Secrets
from mercatrix.venue import prism_wire as w
from mercatrix.venue.chain import (
    HieroChain,
    approve_body,
    cancel_authorization_params,
    contract_call_body,
    topic_submit_body,
)
from mercatrix.venue.signer import AllowlistSigner, SignRefused, SignRequest

PRISM = ALLOW["contract_call_prism"]
USDC = ALLOW["token_approve_usdc"]
TOPIC = ALLOW["topic_message_submit"]
ACCT = "0.0.10976519"
CALL = cancel_authorization_params(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"))
HBAR = 100_000_000  # tinybars


def _bound(acct: str = ACCT) -> AllowlistSigner:
    k = PrivateKey.generate("ed25519").to_string_der()  # throwaway
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=k), dict(ALLOW), Usd(4.0),  # type: ignore[arg-type]
                           account_id=acct)


def _set(body: bytes, payer: int = 10976519, gas: int | None = None, fee: int | None = None) -> bytes:
    b = transaction_pb2.TransactionBody.FromString(body)
    b.transactionID.accountID.CopyFrom(bt.AccountID(shardNum=0, realmNum=0, accountNum=payer))
    if gas is not None:
        b.contractCall.gas = gas
    if fee is not None:
        b.transactionFee = fee
    return b.SerializeToString()


# --- L-a --------------------------------------------------------------------------------------


def test_bound_signer_accepts_normal_cancel() -> None:
    _bound().sign(SignRequest("contract_call_prism", PRISM, _set(contract_call_body(PRISM, CALL), fee=5 * HBAR), None))


@pytest.mark.parametrize(("kind", "target", "body", "amount"), [
    ("contract_call_prism", PRISM, _set(contract_call_body(PRISM, CALL), gas=300_001), None),
    ("contract_call_prism", PRISM, _set(contract_call_body(PRISM, CALL), gas=15_000_000, fee=10**12), None),
    ("contract_call_prism", PRISM, _set(contract_call_body(PRISM, CALL), fee=5 * HBAR + 1), None),
    ("token_approve_usdc", USDC, _set(approve_body(USDC, ACCT, PRISM, 4_000_000), fee=3 * HBAR + 1), Usd(4.0)),
    ("topic_message_submit", TOPIC, _set(topic_submit_body(TOPIC, b"r"), fee=2 * HBAR + 1), None),
], ids=["gas", "gas_and_fee", "call_fee", "approve_fee", "hcs_fee"])
def test_signer_caps_gas_and_fee(kind: str, target: str, body: bytes, amount: Usd | None) -> None:
    """Spec 7.3 fee per transaction is also the signer's cap: approve Hbar(3), cancelAuthorization Hbar(5) and
    gas <= 300_000, HCS Hbar(2). Over the cap -> refused."""
    with pytest.raises(SignRefused, match="gas|fee"):
        _bound().sign(SignRequest(kind, target, body, amount))  # type: ignore[arg-type]


def test_sdk_built_bodies_sign_under_the_caps() -> None:
    from test_chain_writes import FakeHederaClient

    client = FakeHederaClient()
    k = PrivateKey.generate("ed25519")
    signer = AllowlistSigner(Secrets(role="agent", hedera_operator_key=k.to_string_der()), dict(ALLOW),  # type: ignore[arg-type]
                             Usd(4.0), key_type="ED25519", account_id=ACCT)
    c = HieroChain("mainnet", ACCT, "https://mirror.invalid", USDC, PRISM, Usd(4.0), signer, 5.0,
                   transport=httpx.MockTransport(lambda r: httpx.Response(404)), client_factory=lambda: client)
    assert c.approve_usdc(Usd(4.0)).status == "SUCCESS"
    assert c.cancel_authorization(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")).status == "SUCCESS"
    assert c.hcs_submit(TOPIC, b"{}", 5.0)[0].status == "SUCCESS"
    assert [b.transactionFee for b in client.bodies] == [3 * HBAR, 5 * HBAR, 2 * HBAR]


# --- L-b --------------------------------------------------------------------------------------


@pytest.mark.parametrize("acct", [None, "", "0x1234"])
def test_unbound_signer_impossible(acct: str | None) -> None:
    with pytest.raises(ValueError, match="account"):
        AllowlistSigner(Secrets(role="agent"), dict(ALLOW), Usd(4.0), account_id=acct)  # type: ignore[arg-type]


def test_signer_refuses_other_payer() -> None:
    with pytest.raises(SignRefused, match="payer"):
        _bound().sign(SignRequest("contract_call_prism", PRISM, _set(contract_call_body(PRISM, CALL), payer=666),
                                  None))


def test_signer_refuses_body_without_payer() -> None:
    with pytest.raises(SignRefused, match="payer"):
        _bound().sign(SignRequest("contract_call_prism", PRISM, contract_call_body(PRISM, CALL), None))


# --- M-a --------------------------------------------------------------------------------------


def test_normal_fail_path_cancel_error_does_not_escape(tmp_path: Path, no_network: None) -> None:
    """Second leg REJECTED (the normal fail path), then the ledger raises while cancelling leg 1: apply() does not
    raise; a HALT reconcile_mismatch is queued (leg 1 could not be cancelled)."""
    r = rig(tmp_path)
    r.fake.fail_next[w.CREATE_INTENT] = [0, 400]

    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("store write failed")

    r.ledger.before_cancel = boom  # type: ignore[method-assign]
    d = quote(400_000, 600_000)
    r.ex.apply(d)  # must not raise
    (h,) = r.ex.take_halts()
    assert h[0] == "reconcile_mismatch" and r.fake.places[0].tx_id in h[1]
    assert r.ex.as_sent(d).code == "leg_rejected"


def test_normal_fail_path_cancel_error_through_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    no_network: None) -> None:
    from test_live_startup import _agent_on
    from test_tick import ApproveAll, Proceed, QuoteStrategy, _records

    from mercatrix import review as review_mod
    from mercatrix.venue.fake import FakePrism
    from mercatrix.venue.prism_read import StubPrismRead

    fake = FakePrism(upstream=StubPrismRead())
    ag, _ = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    fake.fail_next[w.CREATE_INTENT] = [0, 400]

    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("store write failed")

    monkeypatch.setattr(ag.ledger, "before_cancel", boom)
    ag.tick(NOW)  # no exception leaves the tick
    recs = _records(tmp_path)
    assert [x.get("cz") for x in recs if x["k"] == "state"] == ["reconcile_mismatch"]
    assert ("hold", "leg_rejected") in [(x["k"], x.get("code")) for x in recs]


def test_market_list_error_does_not_escape(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)

    def boom() -> list[object]:
        raise RuntimeError("markets read failed")

    r.read.get_markets = boom  # type: ignore[method-assign]
    d = quote(400_000, 600_000)
    assert r.ex.apply(d) == [] and r.fake.places == []
    assert r.ex.as_sent(d).code == "no_market_tick"


# --- L-c --------------------------------------------------------------------------------------


def test_interrupt_during_place_cancels_in_flight(tmp_path: Path, no_network: None) -> None:
    r = rig(tmp_path)
    real = r.orders.place
    n = {"i": 0}

    def place(*a: object) -> object:
        n["i"] += 1
        out = real(*a)  # type: ignore[arg-type]
        if n["i"] == 2:
            raise KeyboardInterrupt  # after the request left
        return out

    r.orders.place = place  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        r.ex.apply(quote(400_000, 600_000))
    assert r.fake.cancels == [p.tx_id for p in r.fake.places] and len(r.fake.cancels) == 2


# --- a queued HALT blocks later places in the same tick ----------------------------------------


def test_queued_halt_blocks_later_places_in_same_tick(tmp_path: Path, no_network: None) -> None:
    from test_gate03_fixes import _boom_on_second

    r = rig(tmp_path)
    _boom_on_second(r, "new_intent_id")
    r.fake.fail_next[w.CANCEL_INTENT] = [503]
    r.ex.apply(quote(400_000, 600_000))
    n = len(r.fake.places)
    d = quote(300_000, None)
    r.ex.apply(d)
    assert len(r.fake.places) == n and r.ex.as_sent(d).code == "halt_pending"
    assert len(r.ex.take_halts()) == 1


def test_throwaway_signer_is_bound() -> None:
    from venue_fakes import throwaway_signer

    assert throwaway_signer().account_id == OWN_ACCOUNT
