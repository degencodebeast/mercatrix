"""R136, R6: the `config` record names the ENS name (the HCS half of the two-way link)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import PAPER_POLICY

from mercatrix.hcslog import HcsLog, JsonlLog, compute_uaid, make_record_log, read_paper_log
from mercatrix.policy import load_policy
from mercatrix.records import MAX_RECORD_BYTES, ConfigRecord, config_summary, decode, encode
from mercatrix.venue.fake import FakeChain

UAID = compute_uaid("0.0.4242", "testnet")
RUN = "01934f5e-7b3c-7abc-8def-0123456789ab"
NAME40 = "a" * 33 + ".eth" + "b" * 3  # 40 ASCII bytes


def test_config_record_names_ens(tmp_path: Path) -> None:
    p, h = load_policy(str(PAPER_POLICY))
    log = JsonlLog(str(tmp_path / "r.jsonl"), UAID, None, ens="mercatrix.eth")
    log.commit_policy(p, h, RUN)
    rec = read_paper_log(str(tmp_path / "r.jsonl"))[0][1]
    assert json.loads(rec)["ens"] == "mercatrix.eth"


def test_config_record_names_ens_on_hcs() -> None:
    p, h = load_policy(str(PAPER_POLICY))
    chain = FakeChain()
    log = HcsLog("0.0.7001", chain, UAID, None, ens="mercatrix.eth")
    log.commit_policy(p, h, RUN)
    assert decode(chain.topics["0.0.7001"][0]).fields["ens"] == "mercatrix.eth"


def test_no_ens_name_no_field(tmp_path: Path) -> None:
    p, h = load_policy(str(PAPER_POLICY))
    log = JsonlLog(str(tmp_path / "r.jsonl"), UAID, None)
    log.commit_policy(p, h, RUN)
    assert "ens" not in json.loads(read_paper_log(str(tmp_path / "r.jsonl"))[0][1])


@pytest.mark.parametrize("bad", ["a" * 41, "é.eth", "bad name.eth", "", "x" * 40 + "y"])
def test_bad_ens_name_fails_closed_at_start(bad: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ens"):
        JsonlLog(str(tmp_path / "r.jsonl"), UAID, None, ens=bad)
    with pytest.raises(ValueError, match="ens"):
        encode(ConfigRecord("ab" * 32, RUN, {}, ens=bad), "ab" * 32, UAID, {})


def test_make_record_log_passes_ens(tmp_path: Path) -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    log = make_record_log(p, None, None, str(tmp_path / "r.jsonl"), UAID, ens="mercatrix.eth")
    assert isinstance(log, JsonlLog) and log.ens == "mercatrix.eth"


def test_worst_config_with_a_40_byte_name_stays_under_1024() -> None:
    p, h = load_policy(str(PAPER_POLICY))
    assert len(NAME40.encode()) == 40
    n = len(encode(ConfigRecord(h, RUN, config_summary(p), ens=NAME40), h, UAID, {}))
    print(f"R6 config record with a 40 B ens name: {n} B")
    assert n < MAX_RECORD_BYTES


def _agent_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for k, v in {"POLICY_PATH": str(PAPER_POLICY), "STORE_PATH": str(tmp_path / "s.db"), "JSONL_PATH": str(tmp_path / "j"),
                 "HEDERA_NETWORK": "testnet", "MIRROR_BASE_URL": "https://m.invalid", "HEDERA_ACCOUNT_ID": "0.0.4242",
                 "EVM_ADDRESS": "ab" * 20}.items():
        monkeypatch.setenv(k, v)


def test_runtime_reads_ens_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from mercatrix.runtime import load_runtime

    _agent_env(monkeypatch, tmp_path)
    monkeypatch.delenv("ENS_NAME", raising=False)
    assert load_runtime("agent").ens_name is None
    monkeypatch.setenv("ENS_NAME", "mercatrix.eth")
    assert load_runtime("agent").ens_name == "mercatrix.eth"
    monkeypatch.setenv("ENS_NAME", "a" * 41)
    with pytest.raises(ValueError, match="ens"):  # fails closed at start, never cut
        load_runtime("agent")


@pytest.mark.parametrize("bad", ["a.eth\n", "a.eth\n\n", "\na.eth"])
def test_ens_name_refuses_trailing_newline(bad: str) -> None:
    from mercatrix.records import check_ens_name

    with pytest.raises(ValueError, match="ens"):
        check_ens_name(bad)
