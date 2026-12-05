"""Gate 04b F5: preflight (R37) and the fee watch (R46) against the REAL HcsLog over a FakeChain."""

from __future__ import annotations

import shutil
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from conftest import LIVE_POLICY
from test_tick import NOW

from mercatrix import preflight as preflight_mod
from mercatrix.cash import FeeWatch
from mercatrix.hcslog import HcsLog
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore
from mercatrix.domain import Usd
from mercatrix.venue.chain import HieroChain, MirrorError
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


def _live(tmp_path: Path, chain: FakeChain) -> tuple[object, ...]:
    pol = tmp_path / "live.toml"
    shutil.copy(LIVE_POLICY, pol)
    pol.chmod(0o444)
    p, h = load_policy(str(pol))
    log = HcsLog(TOPIC, chain, UAID)
    signer = AllowlistSigner(Secrets(role="agent"), {}, p.capital_cap_usd, account_id="0.0.1")
    r = preflight_mod.preflight(p, h, str(pol), chain, log, SqliteStore(str(tmp_path / "s.db")), signer)
    return tuple(c for c in r.checks if c.name in ("policy_hash", "store_missing")) + (log,)


def test_first_mirror_read_error_fails_closed(tmp_path: Path) -> None:
    """Q-04b-G: a topic read that raises is UNKNOWN, not a first run: policy_hash and store_missing FAIL with a read
    error reason (R37: any read error is a FAIL)."""
    chain = FakeChain()

    def down(topic: str, after: int | None) -> list[bytes]:
        raise RuntimeError("mirror down")

    chain.topic_messages = down  # type: ignore[method-assign]
    *checks, log = _live(tmp_path, chain)
    assert [(c.name, c.result) for c in checks] == [("policy_hash", "FAIL"), ("store_missing", "FAIL")]  # type: ignore[attr-defined]
    assert all("read" in c.detail for c in checks)  # type: ignore[attr-defined]
    assert log.read_error() is not None  # type: ignore[attr-defined]


def test_empty_topic_still_passes_as_first_run(tmp_path: Path) -> None:
    """Control: the read works and the topic has no messages: a first run, both checks PASS."""
    *checks, log = _live(tmp_path, FakeChain())
    assert [(c.name, c.result) for c in checks] == [("policy_hash", "PASS"), ("store_missing", "PASS")]  # type: ignore[attr-defined]
    assert log.read_error() is None  # type: ignore[attr-defined]


def _counting_failing_chain(error: Exception) -> tuple[FakeChain, list[int]]:
    chain = FakeChain()
    calls: list[int] = []

    def down(topic: str, after: int | None) -> list[bytes]:
        calls.append(1)
        raise error

    chain.topic_messages = down  # type: ignore[method-assign]
    return chain, calls


def test_read_error_does_not_retry_after_http_403_or_429() -> None:
    """Failing test (no-retry rule): after a first mirror read that failed with HTTP 403 or 429, read_error()
    reports the error and does NOT read the mirror again."""
    for status in (403, 429):
        chain, calls = _counting_failing_chain(MirrorError(f"mirror GET /api/v1/topics/x/messages -> HTTP {status}"))
        log = HcsLog(TOPIC, chain, UAID)
        assert log.last_sequence() is None and len(calls) == 1
        assert log.read_error() is not None and len(calls) == 1, status
        assert log.read_error() is not None and len(calls) == 1, status


def test_read_error_retries_once_after_another_failure() -> None:
    """Control (4b item G kept): a failure that is not 403 or 429 is retried on the next read_error()."""
    chain, calls = _counting_failing_chain(MirrorError("mirror GET /api/v1/topics/x/messages -> HTTP 503"))
    log = HcsLog(TOPIC, chain, UAID)
    assert log.last_sequence() is None and len(calls) == 1
    assert log.read_error() is not None and len(calls) == 2


@pytest.mark.parametrize(("status", "requests_seen"), [(403, 1), (429, 1), (503, 2)])
def test_read_error_retry_through_the_real_chain_mirror_read(status: int, requests_seen: int,
                                                              no_network: None) -> None:
    """The no-retry rule through HieroChain's real mirror read: HTTP 403 and 429 keep the first error with one
    request; 503 is retried once (two requests). Fails if the MirrorError message format drifts."""
    seen: list[str] = []

    def mirror(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(status)

    signer = AllowlistSigner(Secrets(role="agent"), {}, Usd(4.0), account_id="0.0.1")
    chain = HieroChain("mainnet", "0.0.1", "https://mirror.invalid", "0.0.456858", "0.0.10942279", Usd(4.0), signer,
                       5.0, transport=httpx.MockTransport(mirror))
    log = HcsLog(TOPIC, chain, UAID)
    assert log.last_sequence() is None and len(seen) == 1
    assert log.read_error() is not None and len(seen) == requests_seen
    if status != 503:
        assert log.read_error() is not None and len(seen) == 1  # asked again: still one request
