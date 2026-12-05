"""R136: the three "Verify this agent" checks, against a fake resolver built from the same records."""

from __future__ import annotations

from hiero_sdk_python import PrivateKey

from mercatrix import ens
from mercatrix.venue import ens_sig

NAME = "mercatrix.eth"
NOW = 1_800_000_000
UAID = "uaid:aid:abc123;uid=0.0.11"
HASH = "cd" * 32
_KEY = PrivateKey.generate("ecdsa")
ADDR = _KEY.public_key().to_evm_address().to_string().removeprefix("0x").lower()


class FakeReader:
    def __init__(self, text: dict[str, str], data: dict[str, bytes]) -> None:
        self._text, self._data = text, data

    def text(self, name: str, key: str) -> str | None:
        assert name == NAME
        return self._text.get(key)

    def data(self, name: str, key: str) -> bytes | None:
        assert name == NAME
        return self._data.get(key)


def _reader(*, uaid: str = UAID, policy_hash: str = HASH, expires: int = NOW + 86_400, account: str = ADDR,
            signer: PrivateKey = _KEY, sign_for: str = ADDR) -> FakeReader:
    facts = ens.AgentFacts(NAME, uaid, "0.0.7001", policy_hash, "0.0.7001#3", "https://d.example/", "agent")
    td = ens_sig.consent_typed_data(ens_sig.namehash(NAME), 295, sign_for, expires)
    sig = ens_sig.sign_digest(signer.to_bytes_ecdsa_raw(), ens_sig.consent_digest(td))
    return FakeReader(ens.text_records(facts), ens.owned_account_records(account, 295, expires, sig))


def _run(r: FakeReader, *, running: str = HASH, hcs: str = HASH, uaid: str = UAID, hcs_ens: str | None = NAME,
         now: int = NOW) -> list[ens.Check]:
    return ens.verify_agent(r, NAME, running_hash=running, hcs_config_hash=hcs, hcs_uaid=uaid, hcs_ens=hcs_ens,
                            account=ADDR, now=now)


def _oks(cs: list[ens.Check]) -> list[bool]:
    return [c.ok for c in cs]


def test_verify_agent_three_checks() -> None:
    cs = _run(_reader())
    assert [c.name for c in cs] == ["policy_hash", "uaid", "consent"]
    assert _oks(cs) == [True, True, True]


def test_hash_mismatch_fails_only_check_one() -> None:
    assert _oks(_run(_reader(), running="ee" * 32)) == [False, True, True]
    assert _oks(_run(_reader(), hcs="ee" * 32)) == [False, True, True]
    assert _oks(_run(_reader(policy_hash="ee" * 32))) == [False, True, True]


def test_uaid_mismatch_fails_only_check_two() -> None:
    assert _oks(_run(_reader(uaid="uaid:aid:other"))) == [True, False, True]
    assert _oks(_run(_reader(), uaid="uaid:aid:other")) == [True, False, True]


def test_hcs_config_must_name_this_ens_name() -> None:  # the other half of the two-way link
    assert _oks(_run(_reader(), hcs_ens=None)) == [True, False, True]
    assert _oks(_run(_reader(), hcs_ens="other.eth")) == [True, False, True]


def test_bad_signature_fails_check_three() -> None:
    other = PrivateKey.generate("ecdsa")
    assert _oks(_run(_reader(signer=other))) == [True, True, False]  # signed by another key
    assert _oks(_run(_reader(sign_for="11" * 20))) == [True, True, False]  # signed another message


def test_expired_or_too_long_consent_fails_check_three() -> None:
    assert _oks(_run(_reader(expires=NOW - 1))) == [True, True, False]
    assert _oks(_run(_reader(expires=NOW + 3 * 365 * 86_400))) == [True, True, False]


def test_account_not_listed_fails_check_three() -> None:
    assert _oks(_run(_reader(account="22" * 20))) == [True, True, False]


def test_missing_records_fail_closed_without_raising() -> None:
    cs = _run(FakeReader({}, {}))
    assert _oks(cs) == [False, False, False]
    assert all(c.detail for c in cs)
    bad = FakeReader({"agent-context": "not json"}, {"accounts[295]": b"\x01"})
    assert _oks(_run(bad)) == [False, False, False]
