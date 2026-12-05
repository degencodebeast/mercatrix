"""R136 (ENSIP-28): namehash, the Consent typed data, its EIP-712 digest and the sign/recover pair.

Vectors: the ENSIP-1 namehash examples and the ENSIP-28 type hash and Sepolia domain separator [E research 05]."""

from __future__ import annotations

import pytest
from hiero_sdk_python import PrivateKey

from mercatrix.venue import ens_sig

NAME = "mercatrix.eth"
ACCOUNT = "ab" * 20


def test_namehash_vectors() -> None:
    assert ens_sig.namehash("") == bytes(32)
    assert ens_sig.namehash("eth").hex() == "93cdeb708b7545dc668eb9280176169d1c33cfd8ed6f04690a0bcc88a93fc4ae"
    assert ens_sig.namehash("foo.eth").hex() == "de9b09fd7c5f901e23a3f19fecc54828e9c848539801e86591bd9801b019f84f"


def test_consent_type_hash_and_sepolia_domain_separator() -> None:
    assert ens_sig.CONSENT_TYPEHASH.hex() == "8dff32c14409d396587044aa7663b77f60b1d374ec13710f3f0acdc3a810a94d"
    assert ens_sig.domain_separator(11155111).hex() == (
        "0e8de794261382cbb6e04b05bebc36d7e32e3461ee7f992d81fb7236a1419cd6")


def test_typed_data_shape_and_digest_is_rebuilt_from_fields() -> None:
    node = ens_sig.namehash(NAME)
    td = ens_sig.consent_typed_data(node, 295, ACCOUNT, 1_900_000_000)
    assert td["primaryType"] == "Consent"
    assert td["domain"] == {"name": "ENS Name Owned Accounts", "version": "1", "chainId": 11155111}
    assert td["message"] == {"node": "0x" + node.hex(), "accountChainId": 295, "account": "0x" + ACCOUNT,
                             "expiresAt": 1_900_000_000}
    assert [f["name"] for f in td["types"]["Consent"]] == ["node", "accountChainId", "account", "expiresAt"]
    digest = ens_sig.consent_digest(td)
    assert len(digest) == 32
    other = ens_sig.consent_typed_data(node, 295, ACCOUNT, 1_900_000_001)
    assert ens_sig.consent_digest(other) != digest
    assert ens_sig.parse_typed_data(ens_sig.typed_data_bytes(td)) == td


def test_sign_digest_recovers_to_the_key_address() -> None:
    k = PrivateKey.generate("ecdsa")
    address = k.public_key().to_evm_address().to_string().removeprefix("0x").lower()
    digest = ens_sig.consent_digest(ens_sig.consent_typed_data(ens_sig.namehash(NAME), 295, address, 1_900_000_000))
    sig = ens_sig.sign_digest(k.to_bytes_ecdsa_raw(), digest)
    assert len(sig) == 65 and sig[64] in (27, 28)
    assert ens_sig.recover(digest, sig) == address
    assert ens_sig.recover(bytes(32), sig) != address
    s = int.from_bytes(sig[32:64], "big")
    assert s <= ens_sig.SECP256K1_N // 2  # low-S


@pytest.mark.parametrize("bad", [b"", b"\x00" * 64, b"\x00" * 65])
def test_recover_refuses_bad_signatures(bad: bytes) -> None:
    with pytest.raises(ValueError):
        ens_sig.recover(bytes(32), bad)
