"""R9: the signer signs only the four allowed kinds with fixed targets; body checks; key text never leaks."""

from __future__ import annotations

import pytest
from hiero_sdk_python import PrivateKey
from hiero_sdk_python.hapi.services import basic_types_pb2 as bt
from hiero_sdk_python.hapi.services import crypto_transfer_pb2 as ct
from hiero_sdk_python.hapi.services import crypto_update_pb2 as cu
from hiero_sdk_python.hapi.services import transaction_pb2
from hypothesis import given
from hypothesis import strategies as st

from mercatrix.domain import Usd
from mercatrix.secrets import Secrets
from mercatrix.venue.chain import approve_body, contract_call_body, topic_submit_body
from mercatrix.venue.signer import AllowlistSigner, SignRefused, SignRequest, TxKind

USDC = "0.0.456858"
PRISM = "0.0.10942279"
TOPIC = "0.0.11735488"
OWNER = "0.0.1001"
CAP = Usd(4.0)
ALLOW: dict[TxKind, str] = {
    "token_approve_usdc": USDC,
    "contract_call_prism": PRISM,
    "topic_message_submit": TOPIC,
    "prism_login_challenge": "prism",
}


def _key() -> tuple[PrivateKey, str]:
    k = PrivateKey.generate("ed25519")  # throwaway key, made in the test, never stored
    return k, k.to_string_der()


def _signer(key_text: str | None = None) -> AllowlistSigner:
    if key_text is None:
        key_text = _key()[1]
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=key_text), ALLOW, CAP, account_id=OWNER)


def _transfer_body() -> bytes:
    a = bt.AccountID(shardNum=0, realmNum=0, accountNum=1001)
    b = bt.AccountID(shardNum=0, realmNum=0, accountNum=666)
    transfers = bt.TransferList(accountAmounts=[bt.AccountAmount(accountID=a, amount=-5),
                                                bt.AccountAmount(accountID=b, amount=5)])
    return transaction_pb2.TransactionBody(cryptoTransfer=ct.CryptoTransferTransactionBody(transfers=transfers)
                                           ).SerializeToString()


def _token_transfer_body() -> bytes:
    tl = bt.TokenTransferList(token=bt.TokenID(shardNum=0, realmNum=0, tokenNum=456858), transfers=[
        bt.AccountAmount(accountID=bt.AccountID(shardNum=0, realmNum=0, accountNum=1001), amount=-4_000_000),
        bt.AccountAmount(accountID=bt.AccountID(shardNum=0, realmNum=0, accountNum=666), amount=4_000_000)])
    return transaction_pb2.TransactionBody(cryptoTransfer=ct.CryptoTransferTransactionBody(tokenTransfers=[tl])
                                           ).SerializeToString()


def _account_update_body() -> bytes:
    return transaction_pb2.TransactionBody(cryptoUpdateAccount=cu.CryptoUpdateTransactionBody(
        accountIDToUpdate=bt.AccountID(shardNum=0, realmNum=0, accountNum=1001))).SerializeToString()


GOOD = [
    SignRequest("token_approve_usdc", USDC, approve_body(USDC, OWNER, PRISM, 4_000_000), CAP),
    SignRequest("contract_call_prism", PRISM, contract_call_body(PRISM, b"\x40\x52\x6e\x47" + bytes(32), payer=OWNER),
                None),
    SignRequest("topic_message_submit", TOPIC, topic_submit_body(TOPIC, b'{"k":"hold"}', payer=OWNER), None),
    SignRequest("prism_login_challenge", "prism", b"123456789012", None),
]

BAD = {
    "crypto_transfer_as_approve": SignRequest("token_approve_usdc", USDC, _transfer_body(), CAP),
    "crypto_transfer_as_call": SignRequest("contract_call_prism", PRISM, _transfer_body(), None),
    "token_transfer_as_submit": SignRequest("topic_message_submit", TOPIC, _token_transfer_body(), None),
    "account_update_as_call": SignRequest("contract_call_prism", PRISM, _account_update_body(), None),
    "approve_over_cap": SignRequest("token_approve_usdc", USDC, approve_body(USDC, OWNER, PRISM, 5_000_000),
                                    Usd(5.0)),
    "approve_body_over_cap": SignRequest("token_approve_usdc", USDC, approve_body(USDC, OWNER, PRISM, 5_000_000),
                                         CAP),
    "approve_other_spender": SignRequest("token_approve_usdc", USDC, approve_body(USDC, OWNER, "0.0.666", 4_000_000),
                                         CAP),
    "approve_other_token": SignRequest("token_approve_usdc", USDC,
                                       approve_body("0.0.999", OWNER, PRISM, 4_000_000), CAP),
    "other_contract_target": SignRequest("contract_call_prism", "0.0.666", contract_call_body("0.0.666", b""), None),
    "other_contract_body": SignRequest("contract_call_prism", PRISM, contract_call_body("0.0.666", b""), None),
    "call_with_hbar": SignRequest("contract_call_prism", PRISM, contract_call_body(PRISM, b"", 1), None),
    "other_topic_target": SignRequest("topic_message_submit", "0.0.7", topic_submit_body("0.0.7", b"x"), None),
    "other_topic_body": SignRequest("topic_message_submit", TOPIC, topic_submit_body("0.0.7", b"x"), None),
    "login_tx_body": SignRequest("prism_login_challenge", "prism", _transfer_body(), None),
    "login_other_target": SignRequest("prism_login_challenge", "other", b"123", None),
    "amount_on_call": SignRequest("contract_call_prism", PRISM, contract_call_body(PRISM, b""), Usd(1.0)),
    "garbage_body": SignRequest("topic_message_submit", TOPIC, b"\xff\xff\xff", None),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_signer_rejects_transfer(name: str) -> None:
    """R9: transfers, account updates, approve > cap, other contract, other topic -> SignRefused."""
    k, text = _key()
    s = _signer(text)
    with pytest.raises(SignRefused) as e:
        s.sign(BAD[name])
    assert text not in str(e.value) and k.to_string_raw() not in str(e.value)


_HEDERA_GOOD = [r for r in GOOD if r.kind != "prism_login_challenge"]  # the Prism kinds are in test_prism_order_wire


@pytest.mark.parametrize("req", _HEDERA_GOOD, ids=[r.kind for r in _HEDERA_GOOD])
def test_signer_signs_allowed_kinds(req: SignRequest) -> None:
    k, text = _key()
    sig = _signer(text).sign(req)
    assert k.public_key().verify(sig, req.body) is None  # raises on a bad signature


def test_signer_refuses_kind_missing_from_allowlist() -> None:
    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=_key()[1]), {"token_approve_usdc": USDC}, CAP,
                       account_id=OWNER)
    with pytest.raises(SignRefused, match="not on the allowlist"):
        s.sign(GOOD[2])


def test_signer_empty_topic_entry_refuses() -> None:
    """PAPER has no HCS topic: an empty allowlist entry refuses every topic message."""
    allow = dict(ALLOW)
    allow["topic_message_submit"] = ""
    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=_key()[1]), allow, CAP, account_id=OWNER)
    with pytest.raises(SignRefused):
        s.sign(SignRequest("topic_message_submit", "", topic_submit_body(TOPIC, b"x"), None))


@pytest.mark.parametrize("bad_key", ["not-a-key-SECRETVALUE", "302e020100300506032b6570SECRET", "0x1234zz"])
def test_key_parse_error_hides_key(bad_key: str) -> None:
    s = _signer(bad_key)
    with pytest.raises(SignRefused) as e:
        s.sign(GOOD[3])
    assert "did not parse" in str(e.value)
    assert bad_key not in str(e.value) and "SECRET" not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_no_key_refuses() -> None:
    s = AllowlistSigner(Secrets(role="agent"), ALLOW, CAP, account_id=OWNER)
    with pytest.raises(SignRefused, match="no operator key"):
        s.sign(GOOD[3])


def test_signer_repr_has_no_key() -> None:
    _, text = _key()
    assert text not in repr(_signer(text))


_kinds = st.sampled_from(["token_approve_usdc", "contract_call_prism", "topic_message_submit", "transfer"])
_targets = st.sampled_from([USDC, PRISM, TOPIC, "0.0.666", "0.0.7"])


@given(kind=_kinds, target=_targets, body_target=_targets, amount=st.integers(0, 10_000_000),
       hbar=st.integers(0, 3))
def test_signer_signs_only_exact_allowed_shapes(kind: str, target: str, body_target: str, amount: int,
                                                 hbar: int) -> None:
    """Property: a request is signed iff it is an allowed kind, its target and body target are the fixed ones,
    and (approve) the amount is exactly the cap, (call) no HBAR is sent."""
    if kind == "token_approve_usdc":
        req = SignRequest("token_approve_usdc", target, approve_body(body_target, OWNER, PRISM, amount),
                          Usd(amount / 1_000_000))
        ok = target == USDC and body_target == USDC and amount == 4_000_000
    elif kind == "contract_call_prism":
        req = SignRequest("contract_call_prism", target, contract_call_body(body_target, bytes.fromhex("40526e47") + bytes(32), hbar,
                                                                          payer=OWNER), None)
        ok = target == PRISM and body_target == PRISM and hbar == 0
    elif kind == "topic_message_submit":
        req = SignRequest("topic_message_submit", target, topic_submit_body(body_target, b"m", payer=OWNER), None)
        ok = target == TOPIC and body_target == TOPIC
    else:
        req = SignRequest("contract_call_prism", target, _transfer_body(), None)
        ok = False
    s = _signer(SIGNER_KEY)
    if ok:
        assert s.sign(req)
    else:
        with pytest.raises(SignRefused):
            s.sign(req)


SIGNER_KEY = PrivateKey.generate("ed25519").to_string_der()  # throwaway, module scope for the property test


@pytest.mark.parametrize("key_type", ["ED25519", "ECDSA_SECP256K1"])
def test_signer_key_forms(key_type: str) -> None:
    """A DER key parses whatever the account key type; a raw 32-byte hex key uses the mirror node's key type."""
    k = PrivateKey.generate("ed25519" if key_type == "ED25519" else "ecdsa")
    for text in (k.to_string_der(), k.to_string_raw()):
        s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=text), ALLOW, CAP, key_type=key_type,  # type: ignore[arg-type]
                            account_id=OWNER)
        assert s.public_key().to_bytes_raw() == k.public_key().to_bytes_raw()


# --- positive tests: each allowed LIVE signing kind, with the signer bound to our account (as make_venue binds it)

OUR = "0.0.10976519"


def _bound(key_text: str) -> AllowlistSigner:
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=key_text), ALLOW, CAP, account_id=OUR)


def _paid_by(body: bytes, account: str) -> bytes:
    b = transaction_pb2.TransactionBody.FromString(body)
    s, r, n = (int(x) for x in account.split("."))
    b.transactionID.accountID.CopyFrom(bt.AccountID(shardNum=s, realmNum=r, accountNum=n))
    return b.SerializeToString()


def test_signer_signs_usdc_approve_at_cap() -> None:
    """B4: USDC 0.0.456858 to the Prism contract 0.0.10942279, owner and payer = our account, amount = USD 4 cap."""
    k, text = _key()
    body = _paid_by(approve_body(USDC, OUR, PRISM, 4_000_000), OUR)
    sig = _bound(text).sign(SignRequest("token_approve_usdc", USDC, body, CAP))
    k.public_key().verify(sig, body)


def test_signer_signs_cancel_authorization() -> None:
    """The on-chain half of a Prism cancel: cancelAuthorization(uint128 tx id) on the Prism contract, no HBAR."""
    from mercatrix.domain import IntentId
    from mercatrix.venue.chain import cancel_authorization_params

    k, text = _key()
    params = cancel_authorization_params(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"))
    body = _paid_by(contract_call_body(PRISM, params), OUR)
    sig = _bound(text).sign(SignRequest("contract_call_prism", PRISM, body, None))
    k.public_key().verify(sig, body)


def test_signer_signs_hcs_submit_to_our_topic() -> None:
    k, text = _key()
    record = b'{"k":"hold","code":"stub"}'
    body = _paid_by(topic_submit_body(TOPIC, record), OUR)
    sig = _bound(text).sign(SignRequest("topic_message_submit", TOPIC, body, None))
    k.public_key().verify(sig, body)


def test_signer_signs_login_challenge_as_a_hedera_message() -> None:
    """The login kind signs the Hedera message built from the challenge (fact sheet 2), with an ECDSA key; an
    ED25519 key is refused."""
    from mercatrix.venue.prism_sig import login_message

    k = PrivateKey.generate_ecdsa()
    s = _signer(k.to_string_der())
    sig = s.sign(SignRequest("prism_login_challenge", "prism", b"4815162342", None))
    k.public_key().verify_ecdsa(sig, login_message("4815162342"))
    with pytest.raises(SignRefused, match="ECDSA"):
        _signer().sign(SignRequest("prism_login_challenge", "prism", b"4815162342", None))


def test_bound_signer_signs_sdk_built_bodies() -> None:
    """End to end through HieroChain and the SDK (fake client, offline): approve, cancelAuthorization and HCS
    submit all sign with the account-bound signer, because the SDK sets payer = our account."""
    import httpx
    from test_chain_writes import FakeHederaClient

    from mercatrix.domain import IntentId
    from mercatrix.venue.chain import HieroChain

    k = PrivateKey.generate("ed25519")
    signer = AllowlistSigner(Secrets(role="agent", hedera_operator_key=k.to_string_der()), ALLOW, CAP,
                             key_type="ED25519", account_id=OUR)
    client = FakeHederaClient()
    chain = HieroChain("mainnet", OUR, "https://mirror.invalid", USDC, PRISM, CAP, signer, 5.0,
                       transport=httpx.MockTransport(lambda r: httpx.Response(404)), client_factory=lambda: client)
    assert chain.approve_usdc(CAP).status == "SUCCESS"
    assert chain.cancel_authorization(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")).status == "SUCCESS"
    assert chain.hcs_submit(TOPIC, b'{"k":"hold"}', 5.0)[0].status == "SUCCESS"
    assert [b.WhichOneof("data") for b in client.bodies] == ["cryptoApproveAllowance", "contractCall",
                                                             "consensusSubmitMessage"]
    assert client.sig_counts == [1, 1, 1]
