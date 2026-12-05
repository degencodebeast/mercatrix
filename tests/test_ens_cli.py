"""R136: the builder's ENS commands. Dry runs read no key and make no call; signing reads the key only with
--sign and prints the signature, never the key."""

from __future__ import annotations

import json

import pytest
from hiero_sdk_python import PrivateKey

from mercatrix import ens, ens_cli
from mercatrix.venue import ens_sig

NAME = "mercatrix.eth"
_KEY = PrivateKey.generate("ecdsa")
ADDR = _KEY.public_key().to_evm_address().to_string().removeprefix("0x").lower()
NOW = 1_800_000_000
TEXT_ARGS = ["text", "--name", NAME, "--uaid", "uaid:aid:x;uid=0.0.5", "--topic", "0.0.7001", "--policy-hash", "cd" * 32,
             "--config-ref", "0.0.7001#3", "--dashboard", "https://d.example/", "--description", "agent",
             "--resolver", "0x" + "11" * 20]


def test_text_prints_records_and_calldata(capsys: pytest.CaptureFixture[str]) -> None:
    assert ens_cli.main(TEXT_ARGS) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["network"] == "sepolia" and out["to"] == "0x" + "11" * 20
    keys = [t["key"] for t in out["transactions"]]
    assert keys == ["agent-context", "agent-endpoint[web]", "description"]
    node = ens_sig.namehash(NAME)
    for t in out["transactions"]:
        assert bytes.fromhex(t["calldata"][2:]) == ens.set_text_calldata(node, t["key"], t["value"])


def test_consent_dry_run_reads_no_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", "must-not-be-read")
    args = ["consent", "--name", NAME, "--account-evm", ADDR, "--account-id", "0.0.5", "--expires-at", str(NOW + 1000),
            "--resolver", "0x" + "11" * 20]
    assert ens_cli.main(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["signed"] is False and "signature" not in out
    assert out["typed_data"] == ens_sig.consent_typed_data(ens_sig.namehash(NAME), 295, ADDR, NOW + 1000)
    assert "must-not-be-read" not in json.dumps(out)


def test_consent_sign_prints_signature_and_records(monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", _KEY.to_string_der())
    exp = NOW + 1000
    args = ["consent", "--name", NAME, "--account-evm", ADDR, "--account-id", "0.0.5", "--expires-at", str(exp),
            "--resolver", "0x" + "11" * 20, "--sign", "--now", str(NOW)]
    assert ens_cli.main(args) == 0
    raw = capsys.readouterr().out
    assert _KEY.to_string_der() not in raw
    out = json.loads(raw)
    sig = bytes.fromhex(out["signature"][2:])
    td = ens_sig.consent_typed_data(ens_sig.namehash(NAME), 295, ADDR, exp)
    assert ens_sig.recover(ens_sig.consent_digest(td), sig) == ADDR
    assert [t["key"] for t in out["transactions"]] == ["accounts[295]", f"accounts[295][0x{ADDR}]"]


def test_sign_refuses_an_account_that_is_not_the_key(monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", _KEY.to_string_der())
    args = ["consent", "--name", NAME, "--account-evm", "11" * 20, "--account-id", "0.0.5", "--expires-at",
            str(NOW + 1000), "--resolver", "0x" + "11" * 20, "--sign", "--now", str(NOW)]
    assert ens_cli.main(args) == 1
    assert _KEY.to_string_der() not in capsys.readouterr().err
