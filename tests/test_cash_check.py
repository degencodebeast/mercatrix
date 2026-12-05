"""R131 periodic cash check and R46 HCS fee warning (ticket 4b). Driven through agent.tick on the real preflight
fixture; the mirror node is FakeChain (or a MockTransport for the fee read)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from test_rearm import armed as armed  # noqa: PLC0414
from test_tick import NOW

from mercatrix.domain import MarketId, TradingState, Usd
from mercatrix.store import StoreEvent
from mercatrix.venue.chain import HieroChain

MKT = MarketId("m-1")
EVERY = 600  # Policy.cash_check_every_s


@pytest.fixture
def ag(armed: Any) -> Any:
    return armed


def _t(s: float) -> Any:
    return NOW + timedelta(seconds=s)


def _tick_to_check(ag: Any) -> Any:
    """Tick once (starts the clock of the check), then return the time of the first due check."""
    ag.tick(_t(10))
    return _t(10 + EVERY)


class Counting:
    """Counts the agent's chain balance reads and portfolio reads."""

    def __init__(self, ag: Any) -> None:
        self.balances = 0
        self.portfolios = 0
        real_b, real_p = ag.chain.usdc_balance, ag.read.get_portfolio

        def bal() -> Usd:
            self.balances += 1
            return real_b()

        def port(*a: Any, **k: Any) -> Any:
            self.portfolios += 1
            return real_p(*a, **k)

        ag.chain.usdc_balance = bal
        ag.read.get_portfolio = port


def _kinds(ag: Any, kind: str) -> list[StoreEvent]:
    return list(ag.store.events(kind))


def test_single_mismatch_no_halt(ag: Any) -> None:
    due = _tick_to_check(ag)
    ag.chain.usdc = Usd(4.4 - 0.30)  # below the ledger by USD 0.30: over the 0.05 tolerance, under a unit
    ag.tick(due)
    assert ag.risk.state()[0] != TradingState.HALTED
    ag.chain.usdc = Usd(4.4)  # the lag cleared: the next tick re-checks and the alarm ends
    ag.tick(due + timedelta(seconds=10))
    assert ag.risk.state()[0] != TradingState.HALTED
    assert not ag.risk.reduce_only(MKT, ag.ledger.view())
    ag.tick(due + timedelta(seconds=20))
    ag.chain.usdc = Usd(4.1)
    ag.tick(due + timedelta(seconds=30))  # one new mismatch is again only a first one: no halt
    assert ag.risk.state()[0] != TradingState.HALTED


def test_first_mismatch_reduce_only_and_recheck_next_tick(ag: Any) -> None:
    due = _tick_to_check(ag)
    ag.chain.usdc = Usd(4.1)
    c = Counting(ag)
    ag.tick(due)
    assert c.balances == 1
    assert c.portfolios >= 2  # the tick's own read and the immediate portfolio read
    assert ag.risk.reduce_only(MKT, ag.ledger.view())
    ag.tick(due + timedelta(seconds=10))  # the NEXT tick re-checks, not 10 minutes later
    assert c.balances == 2


def test_periodic_cash_check_halts_after_two(ag: Any) -> None:
    due = _tick_to_check(ag)
    ag.chain.usdc = Usd(4.1)
    ag.tick(due)
    assert ag.risk.state()[0] != TradingState.HALTED
    ag.tick(due + timedelta(seconds=10))  # the second mismatch in a row
    assert ag.risk.state() == (TradingState.HALTED, "balance_mismatch")
    assert [e.data["result"] for e in _kinds(ag, "cash_check")] == ["mismatch", "mismatch"]


def test_big_mismatch_halts_at_once(ag: Any) -> None:
    due = _tick_to_check(ag)
    ag.chain.usdc = Usd(4.4 - 1.5)  # more than one unit: a timing lag cannot explain it
    ag.tick(due)
    assert ag.risk.state() == (TradingState.HALTED, "balance_mismatch")


def test_pending_fill_within_range_no_alarm(ag: Any) -> None:
    """A fill just before the check: the balance may or may not have moved yet; both are in the range."""
    due = _tick_to_check(ag)
    ag.store.append(StoreEvent("fill", due - timedelta(seconds=5), {
        "fill_id": "f1", "intent": "i-1", "market": "m-1", "side": "BUY_YES", "shares": 1_000_000, "price": 500_000,
        "fee_usd": 0.0}))
    ag.chain.usdc = Usd(4.4)  # not moved yet
    ag.tick(due)
    assert [e.data["result"] for e in _kinds(ag, "cash_check")] == ["ok"]
    ag.chain.usdc = Usd(3.9)  # moved by the fill cost
    ag.tick(due + timedelta(seconds=EVERY))
    assert [e.data["result"] for e in _kinds(ag, "cash_check")] == ["ok", "ok"]
    assert not ag.risk.reduce_only(MKT, ag.ledger.view())


def test_cash_check_read_failure_no_halt(ag: Any) -> None:
    due = _tick_to_check(ag)

    def boom() -> Usd:
        raise httpx.ConnectError("mirror down")

    ag.chain.usdc_balance = boom
    ag.tick(due)
    assert ag.risk.state()[0] == TradingState.ACTIVE
    assert [e.data["result"] for e in _kinds(ag, "cash_check")] == ["read_failed"]
    assert not ag.risk.reduce_only(MKT, ag.ledger.view())


def test_three_failed_reads_reduce_only(ag: Any) -> None:
    due = _tick_to_check(ag)

    def boom() -> Usd:
        raise httpx.ConnectError("mirror down")

    real = ag.chain.usdc_balance
    ag.chain.usdc_balance = boom
    for i in range(3):
        ag.tick(due + timedelta(seconds=EVERY * i))
    assert ag.risk.state()[0] == TradingState.ACTIVE  # never a HALT for a blind spot
    assert ag.risk.reduce_only(MKT, ag.ledger.view())
    (w,) = _kinds(ag, "warning")
    assert w.data["code"] == "cash_blind"
    ag.chain.usdc_balance = real
    ag.tick(due + timedelta(seconds=EVERY * 3))
    assert not ag.risk.reduce_only(MKT, ag.ledger.view())


# --- R46 -------------------------------------------------------------------------------------------------------


def test_hcs_fee_warning(ag: Any) -> None:
    """After 100 HCS messages the agent reads the real fee; HBAR that will not last the run is a warning."""
    ag.chain.message_fee_hbar = 0.05
    ag.fee_watch.count = lambda: 0
    ag.tick(_t(10))  # the run's first message count
    ag.fee_watch.count = lambda: 99
    ag.tick(_t(20))
    assert _kinds(ag, "warning") == []  # not yet 100
    ag.fee_watch.count = lambda: 100
    ag.tick(_t(3610))  # 100 messages in one hour -> about 7100 more over the run x 0.05 HBAR >> 27 HBAR
    (w,) = _kinds(ag, "warning")
    assert w.data["code"] == "hcs_fee" and "0.05" in str(w.data["detail"])
    ag.tick(_t(3620))
    assert len(_kinds(ag, "warning")) == 1  # once per hundred, not every tick
    ag.chain.message_fee_hbar = 0.0
    ag.fee_watch.count = lambda: 200
    ag.tick(_t(7300))
    assert len(_kinds(ag, "warning")) == 1  # a cheap fee: no warning


def test_mirror_fee_per_message() -> None:
    """The real read: the mean charged fee of the last N submit-message transactions for the topic."""
    rows = [{"entity_id": "0.0.77", "charged_tx_fee": 8_000_000, "name": "CONSENSUSSUBMITMESSAGE"},
            {"entity_id": "0.0.77", "charged_tx_fee": 10_000_000, "name": "CONSENSUSSUBMITMESSAGE"},
            {"entity_id": "0.0.99", "charged_tx_fee": 99_000_000, "name": "CONSENSUSSUBMITMESSAGE"}]
    seen: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json={"transactions": rows, "links": {"next": None}})

    from mercatrix.secrets import Secrets
    from mercatrix.venue.signer import AllowlistSigner

    signer = AllowlistSigner(Secrets(role="agent"), {}, Usd(4.0), account_id="0.0.1")
    c = HieroChain("mainnet", "0.0.1", "https://mirror.invalid", "0.0.456858", "0.0.2", Usd(4.0), signer, 5.0,
                   transport=httpx.MockTransport(handler))
    assert c.fee_per_message_hbar("0.0.77", 100) == pytest.approx(0.09)
    assert seen[0].url.params["transactiontype"] == "consensussubmitmessage"
    assert seen[0].url.params["account.id"] == "0.0.1"
    with pytest.raises(RuntimeError):
        HieroChain("mainnet", "0.0.1", "https://mirror.invalid", "t", "c", Usd(4.0), signer, 5.0,
                   transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"transactions": [],
                                                                                    "links": {}}))
                   ).fee_per_message_hbar("0.0.77", 100)  # no messages: unknown fee is an error, not zero


# --- gate 04b fix round: F3, F7, F4, F8 ------------------------------------------------------------------------


def _boom() -> Usd:
    raise httpx.ConnectError("mirror down")


def test_blind_reads_after_a_rearm_turn_reduce_only_on_again(ag: Any) -> None:
    """F3: three failed reads turn reduce-only on; a rearm clears it; further failed reads turn it on again."""
    due = _tick_to_check(ag)
    real = ag.chain.usdc_balance
    ag.chain.usdc_balance = _boom
    for i in range(3):
        ag.tick(due + timedelta(seconds=EVERY * i))
    assert ag.risk.reduce_only(MKT, ag.ledger.view())
    ag.chain.usdc_balance = real  # the rearm's preflight needs a readable balance
    ag.risk.halt("operator_stop", "x", now=due + timedelta(seconds=EVERY * 2 + 10))
    ag.store.append(StoreEvent("rearm_request", due + timedelta(seconds=EVERY * 2 + 11), {"request_id": "r", "ack": "ok"}))
    ag.tick(due + timedelta(seconds=EVERY * 2 + 12))  # no check is due in this tick
    assert ag.risk.state() == (TradingState.ACTIVE, "rearm")
    assert not ag.risk.reduce_only(MKT, ag.ledger.view())  # F7: a rearm clears the cash reduce-only
    ag.chain.usdc_balance = _boom
    ag.tick(due + timedelta(seconds=EVERY * 3))  # the next failed read: still blind, so reduce-only again
    assert ag.risk.reduce_only(MKT, ag.ledger.view())


def test_warning_is_logged_at_warning_level(ag: Any, caplog: pytest.LogCaptureFixture) -> None:
    """F4 (R46 "warns the Operator"): every `warning` event is also one WARNING log line, once."""
    ag.chain.message_fee_hbar = 0.05
    ag.fee_watch.count = lambda: 0
    ag.tick(_t(10))
    ag.fee_watch.count = lambda: 100
    with caplog.at_level("WARNING"):
        ag.tick(_t(3610))
        ag.tick(_t(3620))
    lines = [r for r in caplog.records if r.levelname == "WARNING" and "hcs_fee" in r.getMessage()]
    assert len(lines) == 1 and "0.05" in lines[0].getMessage()


def test_failed_fee_read_warns_once(ag: Any, caplog: pytest.LogCaptureFixture) -> None:
    """F8: the first failed fee read is one `hcs_fee_unknown` warning (event and log line); quiet until a read
    succeeds, then the next failure warns again."""
    real = ag.chain.fee_per_message_hbar

    def down(topic: str, n: int) -> float:
        raise RuntimeError("mirror down")

    ag.chain.fee_per_message_hbar = down
    ag.fee_watch.count = lambda: 0
    ag.tick(_t(10))
    with caplog.at_level("WARNING"):
        ag.fee_watch.count = lambda: 100
        ag.tick(_t(20))
        ag.fee_watch.count = lambda: 200
        ag.tick(_t(30))
    unknown = [e for e in _kinds(ag, "warning") if e.data["code"] == "hcs_fee_unknown"]
    assert len(unknown) == 1
    assert len([r for r in caplog.records if "hcs_fee_unknown" in r.getMessage()]) == 1
    ag.chain.fee_per_message_hbar = real
    ag.fee_watch.count = lambda: 300
    ag.tick(_t(40))  # a good read (fee 0.0: no hcs_fee warning) re-arms the unknown warning
    ag.chain.fee_per_message_hbar = down
    ag.fee_watch.count = lambda: 400
    ag.tick(_t(50))
    assert len([e for e in _kinds(ag, "warning") if e.data["code"] == "hcs_fee_unknown"]) == 2
