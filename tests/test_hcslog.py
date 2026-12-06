"""Ticket 5: HcsLog (LIVE RecordLog), HCS-14 UAID, the Hold change filter. Fake chain only: no HCS write."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import PAPER_POLICY, REPO_ROOT

from mercatrix import hcslog as hcslog_mod
from mercatrix.domain import Decision, DecisionKind, MarketId, MatchClass, Prob, TxId, TxResult
from mercatrix.hcslog import HcsLog, JsonlLog, base58, compute_uaid, make_record_log
from mercatrix.policy import load_policy
from mercatrix.records import RecordTooLarge, UnknownRecordKind, decode, encode, uaid_ref
from mercatrix.venue.fake import FakeChain

TOPIC = "0.0.7001"
UAID = compute_uaid("0.0.4242", "testnet")
HASH = "ab" * 32
RUN = "01934f5e-7b3c-7abc-8def-0123456789ab"
T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def _hold(code: str = "no_edge", fair: float = 0.41, at: datetime = T0, market: str = "m1") -> bytes:
    d = Decision(MarketId(market), DecisionKind.HOLD, code, "why", None, MatchClass.ADJUSTABLE, Prob(fair),
                 Prob(0.03), None, None, None)
    return encode(d, HASH, UAID, {"t": at, "ri": "89abcdef"})


def _kinds(chain: FakeChain) -> list[str]:
    return [decode(m).fields["k"] for m in chain.topics.get(TOPIC, [])]  # type: ignore[misc]


def test_base58_vectors() -> None:
    assert base58(b"hello world") == "StV1DL6CwTryKyV"
    assert base58(b"\x00\x00a") == "112g"
    assert base58(b"") == ""


def test_uaid_recompute() -> None:
    """R48: fixed inputs -> fixed UAID, equal to an independent stdlib recompute and to the repo script."""
    canon = ('{"skills":[9,10],"name":"mercatrix","nativeId":"hedera:testnet:0.0.4242","protocol":"hybrid",'
             '"registry":"self","version":"1.0.0"}')
    digest = hashlib.sha384(canon.encode()).digest()
    n, out = int.from_bytes(digest, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"[r] + out
    expected = f"uaid:aid:{out};uid=0;registry=self;proto=hybrid;nativeId=hedera:testnet:0.0.4242"
    assert compute_uaid("0.0.4242", "testnet") == expected
    assert 120 <= len(expected) <= 175
    ran = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "recompute_uaid.py"), "0.0.4242", "--network", "testnet"],
        capture_output=True, text=True, check=True, cwd=REPO_ROOT,
    )
    assert ran.stdout.strip() == expected
    assert compute_uaid("0.0.4242", "mainnet") != expected  # the network is inside the hash


def test_uaid_short_ref() -> None:
    """R48: a Decision `id` is the first 8 hex of sha256 of the UAID in the `identity` record."""
    chain = FakeChain()
    log = HcsLog(TOPIC, chain, UAID)
    p, h = load_policy(str(PAPER_POLICY))
    log.commit_policy(p, h, RUN)
    log.commit_identity(UAID)
    d = Decision(MarketId("m1"), DecisionKind.HOLD, "c", "w", None, None, None, None, None, None, None)
    log.submit(encode(d, h, log.uaid, {"t": T0}), 1.0)
    recs = [decode(m).fields for m in chain.topics[TOPIC]]
    ident = next(r for r in recs if r["k"] == "identity")
    assert ident["id"] == UAID
    short = next(r for r in recs if r["k"] == "hold")["id"]
    assert short == hashlib.sha256(str(ident["id"]).encode()).hexdigest()[:8] == uaid_ref(UAID)


def test_config_first_then_identity() -> None:
    chain = FakeChain()
    log = HcsLog(TOPIC, chain, UAID)
    p, h = load_policy(str(PAPER_POLICY))
    with pytest.raises(RuntimeError):  # R47: identity before config
        log.commit_identity(UAID)
    assert chain.topics.get(TOPIC) is None
    r1 = log.commit_policy(p, h, RUN)
    r2 = log.commit_identity(UAID)
    assert (r1.status, r1.sequence, r2.status, r2.sequence) == ("SUCCESS", 1, "SUCCESS", 2)
    assert _kinds(chain) == ["config", "identity"]
    cfg = decode(chain.topics[TOPIC][0]).fields
    assert cfg["ph"] == h and cfg["run"] == RUN and cfg["id"] == uaid_ref(UAID)
    assert log.latest_config_hash() == h and log.last_sequence() == 2


def test_identity_not_written_after_failed_config() -> None:
    chain = FakeChain(fail_writes=True)
    log = HcsLog(TOPIC, chain, UAID)
    p, h = load_policy(str(PAPER_POLICY))
    assert log.commit_policy(p, h, RUN).status == "FAILED"
    with pytest.raises(RuntimeError):
        log.commit_identity(UAID)


def _push(into: list[str], item: str, result: Any) -> Any:
    into.append(item)
    return result


class _ScriptChain(FakeChain):
    def __init__(self, script: list[object]) -> None:
        super().__init__()
        self.script = script
        self.sent: list[bytes] = []

    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]:
        self.sent.append(message)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step  # type: ignore[return-value]


def test_hcs_receipt_checked() -> None:
    """R49: the receipt status is read; FAILED and UNKNOWN are logged and counted, never raised."""
    ok = (TxResult(TxId("0.0.1@1.1"), "SUCCESS"), 5)
    failed = (TxResult(TxId(""), "FAILED"), None)
    unknown = (TxResult(TxId("0.0.1@1.2"), "UNKNOWN"), None)
    chain = _ScriptChain([ok, failed, unknown, TimeoutError("net"), (TxResult(TxId("x"), "SUCCESS"), None)])
    log = HcsLog(TOPIC, chain, UAID)
    got = [log.submit(_hold(c), 1.0) for c in ("a", "b", "c", "d", "e")]
    assert [(g.status, g.sequence) for g in got] == [
        ("SUCCESS", 5), ("FAILED", 0), ("UNKNOWN", 0), ("UNKNOWN", 0), ("UNKNOWN", 0)]  # no seq: not a success
    assert (log.failed, log.unknown) == (1, 3)
    assert log.last_sequence() == 5
    assert len(chain.sent) == 5  # a failed write is not retried


def test_hcs_submit_size_and_kind_checked() -> None:
    chain = FakeChain()
    log = HcsLog(TOPIC, chain, UAID)
    with pytest.raises(RecordTooLarge):
        log.submit(b'{"k":"hold","pad":"' + b"x" * 1100 + b'"}', 1.0)
    with pytest.raises(UnknownRecordKind):
        log.submit(b'{"k":"status"}', 1.0)
    assert chain.topics.get(TOPIC) is None


def test_hcs_log_state_from_topic_after_restart() -> None:
    chain = FakeChain()
    p, h = load_policy(str(PAPER_POLICY))
    first = HcsLog(TOPIC, chain, UAID)
    first.commit_policy(p, h, RUN)
    first.submit(_hold(), 1.0)
    again = HcsLog(TOPIC, chain, UAID)
    assert again.latest_config_hash() == h
    assert again.last_sequence() == 2
    assert HcsLog("0.0.9", chain, UAID).latest_config_hash() is None
    assert HcsLog("0.0.9", chain, UAID).last_sequence() is None


def test_make_record_log_live_is_hcs(tmp_path: Path) -> None:
    p, _ = load_policy(str(REPO_ROOT / "policy" / "policy.live.toml"))
    log = make_record_log(p, FakeChain(), TOPIC, str(tmp_path / "x.jsonl"), UAID)
    assert isinstance(log, HcsLog)
    with pytest.raises(ValueError):
        make_record_log(p, None, TOPIC, str(tmp_path / "x.jsonl"), UAID)
    assert hcslog_mod.STUB is False


def _make_log(make: str, tmp_path: Path, chain: FakeChain | None = None) -> HcsLog | JsonlLog:
    every = timedelta(minutes=15)
    if make == "hcs":
        return HcsLog(TOPIC, chain or FakeChain(), UAID, hold_every=every)
    return JsonlLog(str(tmp_path / "j.jsonl"), UAID, hold_every=every)


def _decision(kind: DecisionKind, code: str, at: datetime, market: str = "m1", fair: float = 0.41) -> bytes:
    d = Decision(MarketId(market), kind, code, "why", None, MatchClass.ADJUSTABLE, Prob(fair), Prob(0.03),
                 None, None, None)
    return encode(d, HASH, UAID, {"t": at, "ri": "89abcdef"})


@pytest.mark.parametrize("make", ["hcs", "jsonl"])
def test_hold_change_by_code(make: str, tmp_path: Path) -> None:
    """R50 (ticket 29): a Hold logs on a change of (market, code), or once the Policy interval passed since the last
    logged Hold of that (market, code). Prices drift without effect. A Refuse does not end the run; a Quote does.
    Deliberate rule change (ticket 29, controller ruling): a Refuse no longer ends a Hold run, so a per-tick Refuse
    cannot defeat the throttle."""
    log = _make_log(make, tmp_path)

    def n() -> int:
        return log.last_sequence() or 0

    assert log.submit(_hold("a", 0.410), 1.0).sequence == 1
    skipped = log.submit(_hold("a", 0.411, T0 + timedelta(seconds=10)), 1.0)  # F +0.1c, same code
    assert skipped.status == "SUCCESS" and n() == 1
    log.submit(_hold("b", 0.411, T0 + timedelta(seconds=20)), 1.0)  # code changed
    assert n() == 2
    log.submit(_hold("b", 0.436, T0 + timedelta(seconds=30)), 1.0)  # F moved 2.5c: no longer a new Hold
    assert n() == 2
    log.submit(_hold("b", 0.436, T0 + timedelta(minutes=16)), 1.0)  # 15 min since the last logged Hold: heartbeat
    assert n() == 3
    log.submit(_hold("b", 0.436, T0 + timedelta(minutes=17), market="m2"), 1.0)  # another market
    assert n() == 4
    log.submit(_decision(DecisionKind.REFUSE, "x", T0 + timedelta(minutes=17)), 1.0)  # every other Decision logs
    assert n() == 5
    log.submit(_hold("b", 0.436, T0 + timedelta(minutes=17, seconds=5)), 1.0)  # a Refuse does not end the run
    assert n() == 5
    log.submit(_decision(DecisionKind.QUOTE, "q", T0 + timedelta(minutes=17, seconds=6)), 1.0)
    log.submit(_hold("b", 0.436, T0 + timedelta(minutes=17, seconds=7)), 1.0)  # a Quote ends m1's runs: logs
    assert n() == 7
    log.submit(_hold("b", 0.436, T0 + timedelta(minutes=17, seconds=8), market="m2"), 1.0)  # m2 run was not ended
    assert n() == 7


@pytest.mark.parametrize("make", ["hcs", "jsonl"])
def test_repeat_hold_thirty_ticks_drifting_numbers_one_record(make: str, tmp_path: Path) -> None:
    """Ticket 29: 30 ticks of the same Hold with drifting F write one record."""
    log = _make_log(make, tmp_path)
    for i in range(30):
        log.submit(_hold("would_cross", 0.30 + 0.0123 * i, T0 + timedelta(seconds=10 * i)), 1.0)
    assert log.last_sequence() == 1


@pytest.mark.parametrize("make", ["hcs", "jsonl"])
def test_three_codes_on_one_market_each_once_per_window(make: str, tmp_path: Path) -> None:
    """Ticket 29: three Hold codes in every tick of one market: one record each per window, one more each after it."""
    log = _make_log(make, tmp_path)
    codes = ("venue_seed", "would_cross", "outside_tick_band")
    for i in range(30):
        for c in codes:
            log.submit(_hold(c, 0.41 + 0.01 * i, T0 + timedelta(seconds=10 * i)), 1.0)
    assert log.last_sequence() == 3
    for c in codes:
        log.submit(_hold(c, 0.5, T0 + timedelta(minutes=16)), 1.0)
    assert log.last_sequence() == 6


@pytest.mark.parametrize("kind", [DecisionKind.QUOTE, DecisionKind.REPRICE, DecisionKind.PULL, DecisionKind.TAKE])
def test_action_decisions_never_throttled(kind: DecisionKind, tmp_path: Path) -> None:
    log = _make_log("jsonl", tmp_path)
    for i in range(5):
        log.submit(_decision(kind, "same", T0 + timedelta(seconds=i)), 1.0)
    assert log.last_sequence() == 5


@pytest.mark.parametrize("kind", [DecisionKind.QUOTE, DecisionKind.REPRICE, DecisionKind.PULL, DecisionKind.TAKE])
def test_action_decision_ends_that_markets_runs_only(kind: DecisionKind, tmp_path: Path) -> None:
    log = _make_log("jsonl", tmp_path)
    log.submit(_hold("a", at=T0), 1.0)
    log.submit(_hold("a", at=T0, market="m2"), 1.0)
    log.submit(_decision(kind, "act", T0 + timedelta(seconds=1)), 1.0)  # m1
    log.submit(_hold("a", at=T0 + timedelta(seconds=2)), 1.0)  # m1: logs again
    log.submit(_hold("a", at=T0 + timedelta(seconds=2), market="m2"), 1.0)  # m2: still throttled
    assert log.last_sequence() == 4


@pytest.mark.parametrize("make", ["hcs", "jsonl"])
def test_cancel_carrying_hold_is_written_and_restarts_the_run(make: str, tmp_path: Path) -> None:
    """R134 F1: a Hold with reprice_phase "cancel" names the cancelled orders, so it is never dropped. It ends the
    market's runs like an action, so the next plain Hold of that code logs once."""
    log = _make_log(make, tmp_path)
    log.submit(_hold("would_cross", at=T0), 1.0)
    cancel = Decision(MarketId("m1"), DecisionKind.HOLD, "would_cross", "cancelled bid 28c", None,
                      MatchClass.ADJUSTABLE, Prob(0.41), Prob(0.03), None, None, None, reprice_phase="cancel")
    log.submit(encode(cancel, HASH, UAID, {"t": T0 + timedelta(seconds=10)}), 1.0)
    assert log.last_sequence() == 2
    log.submit(_hold("would_cross", at=T0 + timedelta(seconds=20)), 1.0)
    log.submit(_hold("would_cross", at=T0 + timedelta(seconds=30)), 1.0)
    assert log.last_sequence() == 3


def test_refuse_each_tick_does_not_reset_hold_gate(tmp_path: Path) -> None:
    """Ticket 29 cause (c): a per-tick Refuse (no_llm_key) used to end the run of Holds every tick."""
    log = _make_log("jsonl", tmp_path)
    for i in range(30):
        at = T0 + timedelta(seconds=10 * i)
        log.submit(_hold("would_cross", at=at), 1.0)
        log.submit(_decision(DecisionKind.REFUSE, "no_llm_key", at), 1.0)
    assert log.last_sequence() == 31  # 1 Hold + 30 Refuses


def test_dropped_hold_returns_last_written_sequence(tmp_path: Path) -> None:
    """Ticket 27 reads the receipt: a dropped Hold returns the newest written sequence, SUCCESS."""
    log = _make_log("jsonl", tmp_path)
    log.submit(_hold("a"), 1.0)
    log.submit(_decision(DecisionKind.REFUSE, "x", T0), 1.0)
    got = log.submit(_hold("a", at=T0 + timedelta(seconds=10)), 1.0)
    assert (got.status, got.sequence) == ("SUCCESS", 2)


def test_real_paper_sequence_writes_six(tmp_path: Path) -> None:
    """Ticket 29: 120 real PAPER records (seq 554-673, 4 min, 3 markets). 119 Holds on 5 distinct (market, code)
    pairs and one trailing Reprice (which ends only its own market's runs, after every Hold of it). 5 + 1 = 6."""
    items = json.loads((Path(__file__).parent / "fixtures" / "paper_holds_0442z.json").read_text())
    assert len(items) == 120
    log = JsonlLog(str(tmp_path / "j.jsonl"), UAID, hold_every=timedelta(minutes=15))
    for it in items:
        log.submit(json.dumps(it["rec"], separators=(",", ":")).encode(), 1.0)
    assert log.last_sequence() == 6


def test_uaid_matches_sdk_vector(monkeypatch: pytest.MonkeyPatch) -> None:
    """F1 (gate 05): the hash uses the HCS-14 SDK key order (skills, name, nativeId, protocol, registry, version),
    checked against the UAID the SDK made for CashETH (a published ETHGlobal Hedera winner)."""
    got = hcslog_mod.uaid_aid("casheth", "CashETH Seller", "1", "mcp", "hedera:testnet:0.0.11337987", [],
                              uid="0.0.11337987", proto="mcp")
    assert got == ("uaid:aid:3qySZMLB3Vi66NPMjb6xxahguEQmxLktaQSSZhLY2ec6xoaR5mTezhZcg368sn2kby;"
                   "uid=0.0.11337987;registry=casheth;proto=mcp;nativeId=hedera:testnet:0.0.11337987")
    import importlib.util

    spec = importlib.util.spec_from_file_location("recompute_uaid", REPO_ROOT / "scripts" / "recompute_uaid.py")
    assert spec and spec.loader
    script = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # no scripts/__pycache__ (other tests scan scripts/)
    spec.loader.exec_module(script)
    assert script.uaid_aid("casheth", "CashETH Seller", "1", "mcp", "hedera:testnet:0.0.11337987", [],
                           uid="0.0.11337987", proto="mcp") == got


def test_state_record_resets_hold_gate() -> None:
    """F3 (R50): a Trading state change (a real ACTIVE -> REDUCING `state` record) makes the next identical Hold log."""
    from mercatrix.domain import StateChange, TradingState

    chain = FakeChain()
    log = HcsLog(TOPIC, chain, UAID, hold_every=timedelta(minutes=15))
    log.submit(_hold("a"), 1.0)
    log.submit(_hold("a", at=T0 + timedelta(seconds=5)), 1.0)
    assert log.last_sequence() == 1
    change = StateChange(TradingState.ACTIVE, TradingState.REDUCING, "session_loss", "gate", "half stop",
                         T0 + timedelta(seconds=6))
    log.submit(encode(change, HASH, UAID, {}), 1.0)
    log.submit(_hold("a", at=T0 + timedelta(seconds=10)), 1.0)
    assert _kinds(chain) == ["hold", "state", "hold"]


def test_failed_config_skips_identity_cancel_all_runs_then_halts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    """Q-05-2 A (R47, R49, R27): a FAILED config receipt skips `identity`; the startup cancel-all still runs;
    then the agent halts `hcs_config_failed` (no order without a logged config)."""
    from walking_feeds import use_recorded_feeds

    from mercatrix import agent as agent_mod
    from mercatrix import executor as executor_mod
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets

    use_recorded_feeds(monkeypatch)
    chain = FakeChain(fail_writes=True)
    monkeypatch.setattr(hcslog_mod, "make_record_log",
                        lambda p, _c, _t, _path, uaid, **_kw: HcsLog(TOPIC, chain, uaid))
    order: list[str] = []
    monkeypatch.setattr(executor_mod, "cancel_all_and_wait", lambda *a, **k: _push(order, "cancel_all", 0))
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=TOPIC, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    real_identity = ag.log.commit_identity
    monkeypatch.setattr(ag.log, "commit_identity", lambda u: _push(order, "identity", real_identity(u)))
    halts: list[str] = []
    real_halt = ag.risk.halt
    monkeypatch.setattr(ag.risk, "halt", lambda c, d: _push(halts, c, real_halt(c, d)))
    ag.startup()
    assert order == ["cancel_all"]
    assert halts == ["hcs_config_failed"]


_AGENTS: list[Any] = []  # the Agent the last _startup_on built


class _RaisingChain(FakeChain):
    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]:
        raise TimeoutError("receipt lost")


def _startup_on(chain: FakeChain, left: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
                ) -> tuple[list[str], list[str]]:
    """Agent.startup over an HcsLog on `chain`, with a scripted cancel-all result. Returns (order, halts)."""
    from walking_feeds import use_recorded_feeds

    from mercatrix import agent as agent_mod
    from mercatrix import executor as executor_mod
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets

    use_recorded_feeds(monkeypatch)
    monkeypatch.setattr(hcslog_mod, "make_record_log", lambda p, _c, _t, _path, uaid, **_kw: HcsLog(TOPIC, chain, uaid))
    order: list[str] = []
    monkeypatch.setattr(executor_mod, "cancel_all_and_wait", lambda *a, **k: _push(order, "cancel_all", left))
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=TOPIC, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    _AGENTS.clear()
    _AGENTS.append(ag)
    real_identity = ag.log.commit_identity
    monkeypatch.setattr(ag.log, "commit_identity", lambda u: _push(order, "identity", real_identity(u)))
    halts: list[str] = []
    real_halt = ag.risk.halt
    monkeypatch.setattr(ag.risk, "halt", lambda c, d: _push(halts, c, real_halt(c, d)))
    ag.startup()
    return order, halts


def test_unknown_config_skips_identity_and_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
                                                 ) -> None:
    """Q-05-2 A: an UNKNOWN config receipt (the chain call raised) is not a SUCCESS: no identity, cancel-all, halt."""
    order, halts = _startup_on(_RaisingChain(), 0, tmp_path, monkeypatch)
    assert order == ["cancel_all"] and halts == ["hcs_config_failed"]


def test_failed_config_and_resting_orders_halt_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    no_network: None) -> None:
    """Q-05-2 A: a failed config and own orders still resting give exactly one halt, `resting_after_cancel_all`."""
    order, halts = _startup_on(FakeChain(fail_writes=True), 2, tmp_path, monkeypatch)
    assert order == ["cancel_all"] and halts == ["resting_after_cancel_all"]


def _spy_status(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Collect every Status the agent builds."""
    from mercatrix import agent as agent_mod

    seen: list[Any] = []
    real = agent_mod.Agent._status

    def spy(self: Any, *a: Any, **k: Any) -> Any:
        st = real(self, *a, **k)
        seen.append(st)
        return st

    monkeypatch.setattr(agent_mod.Agent, "_status", spy)
    return seen


def test_status_has_config_and_identity_seq(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
                                            ) -> None:
    """Q-12-F2 A: the Status carries the HCS sequence of this run's `config` and `identity` records."""
    from mercatrix import agent as agent_mod

    chain = FakeChain()
    seen = _spy_status(monkeypatch)
    _startup_on(chain, 0, tmp_path, monkeypatch)
    ag = next(iter(_AGENTS))
    ag.tick(T0)
    st = seen[-1]
    assert (st.config_seq, st.identity_seq) == (1, 2)
    assert agent_mod.status_data(st)["config_seq"] == 1


def test_status_seq_none_when_config_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
                                            ) -> None:
    """A failed config receipt gives config_seq None, and identity is skipped, so identity_seq is None."""

    seen = _spy_status(monkeypatch)
    _startup_on(FakeChain(fail_writes=True), 0, tmp_path, monkeypatch)
    next(iter(_AGENTS)).tick(T0)
    st = seen[-1]
    assert (st.config_seq, st.identity_seq) == (None, None)
