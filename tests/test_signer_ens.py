"""R136 (R9): the `ens_consent` signer kind signs ONLY the exact ENSIP-28 Consent typed data."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from hiero_sdk_python import PrivateKey

from mercatrix.domain import Usd
from mercatrix.secrets import Secrets
from mercatrix.venue import ens_sig
from mercatrix.venue.signer import AllowlistSigner, SignRefused, SignRequest, TxKind

NAME = "mercatrix.eth"
OUR = "0.0.10976519"
NOW = 1_800_000_000.0
EXPIRES = 1_800_000_000 + 86_400 * 365
ALLOW: dict[TxKind, str] = {"ens_consent": NAME}

_KEY = PrivateKey.generate("ecdsa")  # throwaway, made in the test
_ADDR = _KEY.public_key().to_evm_address().to_string().removeprefix("0x").lower()


def _signer(allow: dict[TxKind, str] | None = None) -> AllowlistSigner:
    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=_KEY.to_string_der()),
                        ALLOW if allow is None else allow, Usd(4.0), account_id=OUR, clock=lambda: NOW)
    return s


def _good() -> dict[str, Any]:
    return ens_sig.consent_typed_data(ens_sig.namehash(NAME), 295, _ADDR, EXPIRES)


def _req(td: dict[str, Any], target: str = NAME) -> SignRequest:
    return SignRequest(kind="ens_consent", target=target, body=json.dumps(td, sort_keys=True, separators=(",", ":")).encode(),
                       amount_usd=None)


def test_signer_ens_consent_only() -> None:
    s = _signer()
    sig = s.sign(_req(_good()))
    assert ens_sig.recover(ens_sig.consent_digest(_good()), sig) == _ADDR
    # the signature is not a Hedera-prefixed message: an order-intent shaped body is refused for this kind
    with pytest.raises(SignRefused):
        s.sign(SignRequest(kind="ens_consent", target=NAME, body=b"\x00" * 384, amount_usd=None))


def test_ens_consent_off_by_default() -> None:
    s = _signer(allow={})
    with pytest.raises(SignRefused, match="not on the allowlist"):
        s.sign(_req(_good()))


def _permit() -> dict[str, Any]:
    return {
        "types": {
            "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                             {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"}],
            "Permit": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"},
                       {"name": "value", "type": "uint256"}, {"name": "nonce", "type": "uint256"},
                       {"name": "deadline", "type": "uint256"}],
        },
        "primaryType": "Permit",
        "domain": {"name": "USD Coin", "version": "2", "chainId": 1, "verifyingContract": "0x" + "cd" * 20},
        "message": {"owner": "0x" + _ADDR, "spender": "0x" + "ef" * 20, "value": 10**12, "nonce": 0, "deadline": 2**40},
    }


def test_signer_refuses_permit_typed_data() -> None:
    with pytest.raises(SignRefused):
        _signer().sign(_req(_permit()))


def test_signer_refuses_consent_with_extra_field() -> None:
    s = _signer()
    td = _good()
    td["types"]["Consent"].append({"name": "spender", "type": "address"})
    td["message"]["spender"] = "0x" + "ef" * 20
    with pytest.raises(SignRefused):
        s.sign(_req(td))
    td2 = _good()
    td2["message"]["value"] = 5  # a message field outside the type
    with pytest.raises(SignRefused):
        s.sign(_req(td2))
    td3 = _good()
    td3["extra"] = 1  # a key outside the four
    with pytest.raises(SignRefused):
        s.sign(_req(td3))
    td4 = _good()
    td4["types"]["Spender"] = [{"name": "x", "type": "uint256"}]  # an extra type
    with pytest.raises(SignRefused):
        s.sign(_req(td4))
    td5 = _good()
    td5["domain"]["verifyingContract"] = "0x" + "cd" * 20
    with pytest.raises(SignRefused):
        s.sign(_req(td5))


def _mut(path: tuple[str, str], value: object) -> dict[str, Any]:
    td = copy.deepcopy(_good())
    td[path[0]][path[1]] = value
    return td


@pytest.mark.parametrize("td", [
    _mut(("domain", "chainId"), 1),  # mainnet instead of Sepolia
    _mut(("domain", "chainId"), 295),
    _mut(("domain", "name"), "Other"),
    _mut(("domain", "version"), "2"),
    _mut(("message", "node"), "0x" + ens_sig.namehash("other.eth").hex()),  # a wrong name
    _mut(("message", "account"), "0x" + "11" * 20),  # not our key's address
    _mut(("message", "accountChainId"), 1),
    _mut(("message", "expiresAt"), int(NOW) - 1),  # already expired
    _mut(("message", "expiresAt"), int(NOW) + 3 * 365 * 86_400),  # more than two years
    _mut(("message", "expiresAt"), 0),
    _mut(("message", "expiresAt"), str(EXPIRES)),  # a string, not an int
    _mut(("domain", "chainId"), True),  # a bool is not an int
])
def test_signer_refuses_wrong_chain_or_name(td: dict[str, Any]) -> None:
    with pytest.raises(SignRefused):
        _signer().sign(_req(td))


def test_signer_refuses_target_other_than_the_allowed_name() -> None:
    with pytest.raises(SignRefused):
        _signer().sign(_req(_good(), target="other.eth"))


@pytest.mark.parametrize("body", [b"not json", b"[]", b"{}", b'{"a":1,"a":2}', b""])
def test_signer_refuses_bad_json(body: bytes) -> None:
    with pytest.raises(SignRefused):
        _signer().sign(SignRequest(kind="ens_consent", target=NAME, body=body, amount_usd=None))


def test_non_canonical_json_is_refused() -> None:
    body = json.dumps(_good(), indent=2).encode()  # same content, different bytes: refuse, sign nothing
    with pytest.raises(SignRefused):
        _signer().sign(SignRequest(kind="ens_consent", target=NAME, body=body, amount_usd=None))


def test_ens_consent_needs_an_ecdsa_key() -> None:
    k = PrivateKey.generate("ed25519")
    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=k.to_string_der()), ALLOW, Usd(4.0),
                        account_id=OUR, clock=lambda: NOW)
    with pytest.raises(SignRefused):
        s.sign(_req(_good()))


def test_ens_consent_amount_must_be_none() -> None:
    r = _req(_good())
    with pytest.raises(SignRefused):
        _signer().sign(SignRequest(kind=r.kind, target=r.target, body=r.body, amount_usd=Usd(1.0)))
