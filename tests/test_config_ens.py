"""R136, R6: the `config` record names the ENS name (the HCS half of the two-way link)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import PAPER_POLICY

from mercatrix.hcslog import JsonlLog, compute_uaid, make_record_log, read_paper_log
from mercatrix.policy import load_policy
from mercatrix.records import MAX_RECORD_BYTES, ConfigRecord, config_summary, encode
from mercatrix.venue.fake import FakeChain
from mercatrix.hcslog import HcsLog
from mercatrix.records import decode

UAID = compute_uaid("0.0.4242", "testnet")
RUN = "01934f5e-7b3c-7abc-8def-0123456789ab"
NAME40 = "a" * 33 + ".eth" + "b" * 3  # 40 ASCII bytes


def test_config_record_names_ens(tmp_path: Path) -> None:
    p, h = load_policy(str(PAPER_POLICY))
    log = JsonlLog(str(tmp_path / "r.jsonl"), UAID, None, ens="mercatrix.eth")
    log.commit_policy(p, h, RUN)
    rec = read_paper_log(str(tmp_path / "r.jsonl"))[0]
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
    assert "ens" not in json.loads(read_paper_log(str(tmp_path / "r.jsonl"))[0])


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
