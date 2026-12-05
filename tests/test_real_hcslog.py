"""Gate 04b F5: preflight (R37) and the fee watch (R46) against the REAL HcsLog over a FakeChain."""

from __future__ import annotations

import shutil
from datetime import timedelta
from pathlib import Path

from conftest import LIVE_POLICY
from test_tick import NOW

from mercatrix import preflight as preflight_mod
from mercatrix.cash import FeeWatch
from mercatrix.hcslog import HcsLog
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore
from mercatrix.venue.fake import FakeChain
from mercatrix.venue.signer import AllowlistSigner

TOPIC = "0.0.7777"
UAID = "uaid:aid:test;uid=1"


def test_live_preflight_fails_on_a_config_hash_that_differs(tmp_path: Path) -> None:
    pol = tmp_path / "live.toml"
    shutil.copy(LIVE_POLICY, pol)
    pol.chmod(0o444)
    p, h = load_policy(str(pol))
    chain = FakeChain()
    HcsLog(TOPIC, chain, UAID).commit_policy(p, "ab" * 32, "run-old")  # an earlier run wrote another hash
    log = HcsLog(TOPIC, chain, UAID)  # a restart: nothing in memory, the topic is read through the chain
    assert log.latest_config_hash() == "ab" * 32 and log.last_sequence() == 1
    signer = AllowlistSigner(Secrets(role="agent"), {}, p.capital_cap_usd, account_id="0.0.1")
    store = SqliteStore(str(tmp_path / "s.db"))
    r = preflight_mod.preflight(p, h, str(pol), chain, log, store, signer)
    assert {c.name for c in r.checks if c.result == "FAIL"} >= {"policy_hash"}
    ok = preflight_mod.preflight(p, h, str(pol), chain, log, store, signer, commit_policy=True)
    assert "policy_hash" not in {c.name for c in ok.checks if c.result == "FAIL"}
    same = HcsLog(TOPIC, FakeChain(), UAID)
    same.commit_policy(p, h, "run-1")
    r2 = preflight_mod.preflight(p, h, str(pol), chain, same, store, signer)
    assert "policy_hash" not in {c.name for c in r2.checks if c.result == "FAIL"}


def test_fee_watch_starts_once_last_sequence_is_known(tmp_path: Path) -> None:
    chain = FakeChain(message_fee_hbar=0.05)
    chain.topics[TOPIC] = [b"x"] * 5  # five messages from earlier runs
    log = HcsLog(TOPIC, chain, UAID)
    store = SqliteStore(str(tmp_path / "s.db"))
    watch = FeeWatch(chain, TOPIC, store, log.last_sequence)
    watch.step(NOW)  # the first count (5) starts the run's count
    chain.topics[TOPIC] += [b"x"] * 100
    log2_count = lambda: len(chain.topics[TOPIC])
    watch.count = log2_count
    watch.step(NOW + timedelta(hours=1))
    assert [e.data["code"] for e in store.events("warning")] == ["hcs_fee"]
