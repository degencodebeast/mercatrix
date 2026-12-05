"""Ticket 4b: preflight (R37), process lock (R43), policy commit (R97), the PAPER secrets rule (F-06-1).
Everything runs on fakes: FakeChain, the PAPER JSONL log, a temp SQLite Store; no network."""

from __future__ import annotations

import dataclasses
import os
import shutil
import typing
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import PAPER_POLICY
from test_tick import NOW, _rt
from venue_fakes import paper_order_fakes
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import preflight as preflight_mod
from mercatrix import secrets as secrets_mod
from mercatrix.domain import TradingState, Usd
from mercatrix.policy import Policy
from mercatrix.preflight import AlreadyRunning, ProcessLock
from mercatrix.secrets import Secrets, SecretsMissing, load_secrets
from mercatrix.store import EventKind, StoreEvent

CHECKS = ("secrets", "key", "hbar", "usdc_balance", "allowance", "policy_hash", "policy_file", "cash_ledger",
          "store_format", "store_missing")


@pytest.fixture
def ag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> Iterator[agent_mod.Agent]:
    """A built PAPER agent on a read-only copy of the Policy file (R3), over a FakeChain that passes."""
    pol = tmp_path / "policy.toml"
    shutil.copy(PAPER_POLICY, pol)
    pol.chmod(0o444)
    rt = dataclasses.replace(_rt(tmp_path), policy_path=str(pol))
    use_recorded_feeds(monkeypatch)
    paper_order_fakes(monkeypatch)  # the startup cancel-all talks to a FakePrism
    yield agent_mod.build(rt, Secrets(role="agent"))


def _events(ag: agent_mod.Agent) -> list[StoreEvent]:
    return [e for k in typing.get_args(EventKind) for e in ag.store.events(k)]


def _failed(ag: agent_mod.Agent, commit: bool = False) -> list[str]:
    r = preflight_mod.preflight(ag.policy, ag.policy_hash_hex, ag.rt.policy_path, ag.chain, ag.log, ag.store,
                                ag.signer, commit)
    return [c.name for c in r.checks if c.result == "FAIL"]


def test_preflight_passes_when_all_good(ag: agent_mod.Agent) -> None:
    r = preflight_mod.preflight(ag.policy, ag.policy_hash_hex, ag.rt.policy_path, ag.chain, ag.log, ag.store,
                                ag.signer)
    assert r.ok and tuple(c.name for c in r.checks) == CHECKS
    assert {c.result for c in r.checks} == {"PASS"}  # never UNKNOWN: PASS or FAIL only


def _low_hbar(ag: agent_mod.Agent) -> None:
    ag.chain.hbar = 0.5  # type: ignore[attr-defined]


def _usdc_unreadable(ag: agent_mod.Agent) -> None:
    def boom() -> Usd:
        raise RuntimeError("mirror down")

    ag.chain.usdc_balance = boom  # type: ignore[method-assign]


def _allowance_over_cap(ag: agent_mod.Agent) -> None:
    ag.chain.allowance = Usd(4.5)  # type: ignore[attr-defined]


def _hash_differs(ag: agent_mod.Agent) -> None:
    ag.log.commit_policy(ag.policy, "ab" * 32, "run-old")


def _file_writable(ag: agent_mod.Agent) -> None:
    Path(ag.rt.policy_path).chmod(0o644)


def _cash_off(ag: agent_mod.Agent) -> None:
    ag.store.append(StoreEvent("cash_baseline", NOW, {"usdc": 9.0}))  # the chain holds 4.4


def _store_unreadable(ag: agent_mod.Agent) -> None:
    def boom(*a: object, **k: object) -> Any:
        raise RuntimeError("database disk image is malformed")

    ag.store.events = boom  # type: ignore[method-assign]


def _store_missing(ag: agent_mod.Agent) -> None:
    ag.log.commit_policy(ag.policy, ag.policy_hash_hex, "run-old")  # the topic has a config; the Store is new


@pytest.mark.parametrize(("setup", "name"), [
    (_low_hbar, "hbar"),
    (_usdc_unreadable, "usdc_balance"),
    (_allowance_over_cap, "allowance"),
    (_hash_differs, "policy_hash"),
    (_file_writable, "policy_file"),
    (_cash_off, "cash_ledger"),
    (_store_unreadable, "store_format"),
    (_store_missing, "store_missing"),
])
def test_preflight_fail_closed(ag: agent_mod.Agent, setup: Any, name: str) -> None:
    """R37: each FAIL makes `start` exit non-zero; a read error is a FAIL, never a crash or a pass."""
    setup(ag)
    assert name in _failed(ag)
    assert agent_mod.preflight_gate(ag, False, NOW) != 0


def test_secrets_and_key_fail_in_live(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, no_network: None) -> None:
    """LIVE: a missing key env var is a FAIL `secrets`; a key that does not parse is a FAIL `key` (no key text)."""
    for v in ("HEDERA_OPERATOR_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    pol = tmp_path / "live.toml"
    shutil.copy(PAPER_POLICY.parent / "policy.live.toml", pol)
    pol.chmod(0o444)
    from mercatrix.policy import load_policy
    from mercatrix.store import SqliteStore
    from mercatrix.venue.fake import FakeChain
    from mercatrix.venue.signer import AllowlistSigner

    p, h = load_policy(str(pol))
    assert isinstance(p, Policy) and p.mode == "LIVE"
    bad = Secrets(role="agent", hedera_operator_key="not-a-key-zzzz")
    signer = AllowlistSigner(bad, {}, p.capital_cap_usd, account_id="0.0.1")

    class NoLog:
        def latest_config_hash(self) -> str | None:
            return None

        def last_sequence(self) -> int | None:
            return None

        def read_error(self) -> str | None:
            return None

    r = preflight_mod.preflight(p, h, str(pol), FakeChain(), NoLog(), SqliteStore(str(tmp_path / "s.db")),  # type: ignore[arg-type]
                                signer)
    failed = {c.name: c.detail for c in r.checks if c.result == "FAIL"}
    assert "secrets" in failed and "key" in failed and not r.ok
    assert "not-a-key-zzzz" not in " ".join(failed.values())


def test_allowance_below_cap_passes(ag: agent_mod.Agent) -> None:
    """R37: an allowance below the cap passes (a fill draws it down); at the cap passes; above it fails."""
    ag.chain.allowance = Usd(1.2)  # type: ignore[attr-defined]
    assert "allowance" not in _failed(ag)
    ag.chain.allowance = Usd(4.0)  # type: ignore[attr-defined]
    assert "allowance" not in _failed(ag)
    ag.chain.allowance = Usd(4.01)  # type: ignore[attr-defined]
    assert "allowance" in _failed(ag)


def test_store_missing_no_write(ag: agent_mod.Agent) -> None:
    """R37: an empty Store with a non-empty topic FAILs `store_missing`, writes nothing, and the second start
    fails the same way (no state_change, so no start that looks half-done)."""
    _store_missing(ag)
    assert agent_mod.preflight_gate(ag, False, NOW) != 0
    assert _events(ag) == []
    assert agent_mod.preflight_gate(ag, False, NOW + timedelta(seconds=30)) != 0
    assert _events(ag) == []
    assert "store_missing" in _failed(ag)


def test_preflight_fail_no_readonly_mode(ag: agent_mod.Agent, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """R37: a failed preflight records one HALTED `preflight_fail` state_change and `start` exits non-zero: the
    agent never runs (no read-only mode). The next start comes up HALTED and needs a re-arm."""
    _low_hbar(ag)
    ran: list[str] = []
    monkeypatch.setattr(agent_mod.Agent, "run", lambda self: ran.append("run"))
    monkeypatch.setattr(agent_mod.Agent, "startup", lambda self, commit=False: ran.append("startup"))
    monkeypatch.setattr(agent_mod, "build", lambda rt, secrets, commit=False: ag)
    for k, v in {"POLICY_PATH": ag.rt.policy_path, "STORE_PATH": ag.rt.store_path, "JSONL_PATH": ag.rt.jsonl_path,
                 "HEDERA_NETWORK": "testnet", "MIRROR_BASE_URL": "https://mirror.invalid",
                 "HEDERA_ACCOUNT_ID": "0.0.1", "EVM_ADDRESS": "0x" + "0" * 40}.items():
        monkeypatch.setenv(k, v)
    assert agent_mod.main([]) != 0
    assert ran == []
    (e,) = ag.store.events("state_change")
    assert (e.data["to"], e.data["cz"]) == ("HALTED", "preflight_fail")
    ag.chain.hbar = 27.0  # type: ignore[attr-defined]
    from mercatrix.risk import RiskGate

    assert RiskGate(ag.policy, ag.store).state() == (TradingState.HALTED, "preflight_fail")


def test_cash_ledger_vs_balance(ag: agent_mod.Agent) -> None:
    """R37: the cash ledger is within USD 0.05 of the mirror-node balance, or FAIL."""
    ag.store.append(StoreEvent("cash_baseline", NOW, {"usdc": 4.44}))  # chain 4.40: 0.04 off
    assert "cash_ledger" not in _failed(ag)
    ag.store.append(StoreEvent("cash_adjust_request", NOW, {"request_id": "a-1", "usd": 0.02, "reason": "x"}))
    assert "cash_ledger" in _failed(ag)  # expected 4.46 against 4.40: 0.06 off


# --- R43 -------------------------------------------------------------------------------------------------------


def test_process_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R43: a second instance on the same Store exits before preflight, and before the Store is built."""
    path = str(tmp_path / "s.db.lock")
    first = ProcessLock(path)
    first.acquire()
    second = ProcessLock(path)
    with pytest.raises(AlreadyRunning):
        second.acquire()
    first.release()
    second.acquire()  # free again once the first ended
    second.release()
    # main(): the lock comes first
    for k, v in {"POLICY_PATH": str(PAPER_POLICY), "STORE_PATH": str(tmp_path / "s.db"),
                 "JSONL_PATH": str(tmp_path / "r.jsonl"), "HEDERA_NETWORK": "testnet",
                 "MIRROR_BASE_URL": "https://mirror.invalid", "HEDERA_ACCOUNT_ID": "0.0.1",
                 "EVM_ADDRESS": "0x" + "0" * 40}.items():
        monkeypatch.setenv(k, v)
    held = ProcessLock(str(tmp_path / "s.db") + ".lock")
    held.acquire()

    def never(*a: object, **k: object) -> None:
        raise AssertionError("built or checked before the lock")

    monkeypatch.setattr(agent_mod, "build", never)
    monkeypatch.setattr(preflight_mod, "preflight", never)
    assert agent_mod.main([]) != 0
    held.release()


# --- R97 -------------------------------------------------------------------------------------------------------


def test_commit_policy_writes_config_first(ag: agent_mod.Agent) -> None:
    """R97: an edited Policy fails the hash check; `start --commit-policy` passes it and the new `config` record is
    written at startup, before any order."""
    ag.log.commit_policy(ag.policy, "cd" * 32, "run-old")  # the topic holds the old config
    ag.store.append(StoreEvent("cash_baseline", NOW, {"usdc": 4.4}))  # not a first run
    assert agent_mod.preflight_gate(ag, False, NOW) != 0
    assert agent_mod.preflight_gate(ag, True, NOW) == 0
    assert ag.log.latest_config_hash() == "cd" * 32  # nothing written by the gate itself
    sent: list[str] = []
    real = ag.ex.apply
    ag.ex.apply = lambda d: sent.append("order") or real(d)  # type: ignore[method-assign]
    ag.startup(True)
    assert ag.log.latest_config_hash() == ag.policy_hash_hex
    assert sent == []


# --- F-06-1 ----------------------------------------------------------------------------------------------------


class RecordingEnviron(dict[str, str]):
    def __init__(self, data: dict[str, str]) -> None:
        super().__init__(data)
        self.read: list[str] = []

    def get(self, key: str, default: Any = None) -> Any:
        self.read.append(key)
        return super().get(key, default)

    def __getitem__(self, key: str) -> str:
        self.read.append(key)
        return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        self.read.append(str(key))
        return super().__contains__(key)


def test_paper_load_secrets_never_looks_up_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """F-06-1: PAPER does not even look up the operator key's env name (it used to read and drop it)."""
    env = RecordingEnviron({"HEDERA_OPERATOR_KEY": "k-op", "ANTHROPIC_API_KEY": "k-llm", "STOP_SECRET": "k-stop"})
    monkeypatch.setattr(os, "environ", env)
    for role in ("agent", "web", "kit"):
        s = load_secrets(role, "PAPER")  # type: ignore[arg-type]
        assert s.hedera_operator_key is None
    assert "HEDERA_OPERATOR_KEY" not in env.read
    assert "ANTHROPIC_API_KEY" in env.read  # the other vars are still read in PAPER
    assert secrets_mod.SecretsMissing is SecretsMissing


def test_preflight_refuses_an_ens_name_with_a_non_ecdsa_key(ag: agent_mod.Agent) -> None:
    """R136: the ENSIP-28 consent needs an ECDSA_SECP256K1 key; the mirror node's key type decides (fake response)."""
    live = dataclasses.replace(ag.policy, mode="LIVE")

    def key_check(ens: str | None, key: str) -> preflight_mod.PreflightCheck:
        ag.log.ens = ens  # type: ignore[attr-defined]
        ag.chain.key = key  # type: ignore[attr-defined]
        r = preflight_mod.preflight(live, ag.policy_hash_hex, ag.rt.policy_path, ag.chain, ag.log, ag.store,
                                    ag.signer)
        return next(c for c in r.checks if c.name == "key")

    bad = key_check("mercatrix.eth", "ED25519")
    assert bad.result == "FAIL" and "ECDSA_SECP256K1" in bad.detail
    assert "ECDSA_SECP256K1" not in key_check(None, "ED25519").detail  # no ENS name: the rule is off
    assert "ECDSA_SECP256K1" not in key_check("mercatrix.eth", "ECDSA_SECP256K1").detail
