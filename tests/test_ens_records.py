"""R136: ENSIP-26 text records and ENSIP-28 data records are built from the running config; calldata for the
builder to send. Fakes only: no RPC, no key on a chain."""

from __future__ import annotations

import json

import pytest
from eth_abi import decode as abi_decode
from hiero_sdk_python.utils.crypto_utils import keccak256

from mercatrix import ens
from mercatrix.venue import ens_sig

NAME = "mercatrix.eth"
ACCOUNT = "ab" * 20


def _facts(**kw: str) -> ens.AgentFacts:
    base = {"name": NAME, "uaid": "uaid:aid:abc123;uid=0.0.11;registry=hol;proto=hcs-10;nativeId=hedera:mainnet:0.0.11",
            "topic_id": "0.0.7001", "policy_hash": "cd" * 32, "config_ref": "0.0.7001#3",
            "dashboard_url": "https://dash.example/app", "description": "agent for run r1"}
    base.update(kw)
    return ens.AgentFacts(**base)


def test_ens_records_built_from_config() -> None:
    f = _facts()
    r = ens.text_records(f)
    assert set(r) == {"agent-context", "agent-endpoint[web]", "description"}
    ctx = json.loads(r["agent-context"])
    assert ctx == {"description": f.description, "uaid": f.uaid, "hcs_topic": f.topic_id, "policy_hash": f.policy_hash,
                   "config_ref": f.config_ref, "dashboard": f.dashboard_url}
    assert r["agent-endpoint[web]"] == f.dashboard_url and r["description"] == f.description


@pytest.mark.parametrize("field,value", [("uaid", "uaid:aid:zzz"), ("topic_id", "0.0.9"), ("policy_hash", "ef" * 32),
                                         ("config_ref", "0.0.9#8"), ("dashboard_url", "https://other.example/"),
                                         ("description", "something else")])
def test_every_record_value_follows_its_input(field: str, value: str) -> None:
    assert ens.text_records(_facts(**{field: value})) != ens.text_records(_facts())
    assert value in "".join(ens.text_records(_facts(**{field: value})).values())


def test_dashboard_url_must_be_http() -> None:
    with pytest.raises(ValueError):
        ens.text_records(_facts(dashboard_url="javascript:alert(1)"))


def test_owned_account_records_follow_ensip_28() -> None:
    sig = bytes(range(65))
    r = ens.owned_account_records(ACCOUNT, 295, 1_900_000_000, sig)
    assert set(r) == {"accounts[295]", f"accounts[295][0x{ACCOUNT}]"}
    assert r["accounts[295]"] == bytes(12) + bytes.fromhex(ACCOUNT)
    expires, got = abi_decode(["uint256", "bytes"], r[f"accounts[295][0x{ACCOUNT}]"])
    assert expires == 1_900_000_000 and got == sig


def test_set_text_calldata() -> None:
    node = ens_sig.namehash(NAME)
    data = ens.set_text_calldata(node, "agent-context", "v")
    assert data[:4] == keccak256(b"setText(bytes32,string,string)")[:4]
    n, k, v = abi_decode(["bytes32", "string", "string"], data[4:])
    assert (n, k, v) == (node, "agent-context", "v")


def test_dns_encode_is_the_wire_form() -> None:
    assert ens.dns_encode("mercatrix.eth").hex() == "096d65726361747269780365746800"
    assert ens.dns_encode("a.b.eth") == b"\x01a\x01b\x03eth\x00"
    for bad in ("", ".", "a..eth", "x" * 64 + ".eth"):
        try:
            ens.dns_encode(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


def test_set_data_calldata_uses_the_documented_selector_and_the_dns_name() -> None:
    data = ens.set_data_calldata(NAME, "accounts[295]", b"\x01\x02")
    assert data[:4].hex() == "eb4b73bb"  # setData(bytes,string,bytes) [E research 05]
    n, k, v = abi_decode(["bytes", "string", "bytes"], data[4:])
    assert (n, k, v) == (ens.dns_encode(NAME), "accounts[295]", b"\x01\x02")
    assert n != ens_sig.namehash(NAME)  # the namehash reverts with DNSDecodingFailed on the ENSv2 resolver