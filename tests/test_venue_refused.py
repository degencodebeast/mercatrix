"""Ticket 28 item 4: HTTP 403 or 429 on any Prism call sets one sticky flag. No later Prism request of any kind
leaves the process, the agent HALTs `venue_refused`, and only a new process starts clean. 503 sets nothing."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_live_startup import _agent_on
from test_tick import ApproveAll, Proceed, QuoteStrategy, _records
from venue_fakes import NOW as VNOW
from venue_fakes import M, clients, fake_with_market

from mercatrix import review as review_mod
from mercatrix.domain import IntentId, Micros, Shares, TxId, TxResult
from mercatrix.venue import prism_wire as w
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_orders import VenueRefused
from mercatrix.venue.prism_read import PrismReadError, StubPrismRead

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def _quoting_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    fake = FakePrism(upstream=StubPrismRead())
    ag, orders = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    return ag, fake, orders


def _states(tmp_path: Path) -> list[str | None]:
    return [x.get("cz") for x in _records(tmp_path) if x["k"] == "state"]


def _second_leg_fails(orders) -> None:  # type: ignore[no-untyped-def]
    calls = {"n": 0}
    real = orders.new_intent_id

    def second_fails(now: object) -> IntentId:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("id source failed")
        return real(now)

    orders.new_intent_id = second_fails


def test_403_on_cancel_sends_no_second_cancel_and_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                        no_network: None) -> None:
    ag, fake, orders = _quoting_agent(tmp_path, monkeypatch)
    _second_leg_fails(orders)
    fake.fail_next[w.CANCEL_INTENT] = [403]
    ag.tick(NOW)
    assert fake.requests.count(w.CANCEL_INTENT) == 1
    assert _states(tmp_path) == ["venue_refused"]
    sent = len(fake.requests)
    ag.tick(NOW)
    ag.tick(NOW)
    assert len(fake.requests) == sent  # no Prism request of any kind after the refusal
    assert _states(tmp_path) == ["venue_refused"]  # one state record, not one per tick


def test_429_on_place_halts_and_sends_nothing_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   no_network: None) -> None:
    ag, fake, _ = _quoting_agent(tmp_path, monkeypatch)
    fake.fail_next[w.CREATE_INTENT] = [429]
    ag.tick(NOW)
    assert _states(tmp_path) == ["venue_refused"]
    sent = len(fake.requests)
    ag.tick(NOW)
    assert len(fake.requests) == sent and fake.requests.count(w.CREATE_INTENT) == 1
    statuses = [e.data for e in ag.store.events("status")]
    assert statuses[-1]["trading_state"] == "HALTED" and statuses[-1]["cause"] == "venue_refused"


def test_503_does_not_set_the_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag, fake, orders = _quoting_agent(tmp_path, monkeypatch)
    _second_leg_fails(orders)
    fake.fail_next[w.CANCEL_INTENT] = [503]
    ag.tick(NOW)
    assert not orders.refusal.refused
    assert _states(tmp_path) == ["reconcile_mismatch"]


def test_flag_blocks_later_reads_and_writes_in_the_same_process(no_network: None) -> None:
    fake = fake_with_market()
    read, orders = clients(fake)
    assert read.refusal is orders.refusal  # one flag for both clients, as make_venue builds them
    fake.fail_next[w.GET_BOOK] = [403]
    with pytest.raises(PrismReadError, match="403"):
        read.get_book(M)
    assert orders.refusal.refused
    sent = len(fake.requests)
    with pytest.raises(PrismReadError, match="not sent"):
        read.get_markets()
    assert read.get_portfolio("0x" + "1" * 40).read_ok is False
    with pytest.raises(VenueRefused):
        orders.place(orders.new_intent_id(VNOW), M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    with pytest.raises(VenueRefused):
        orders.cancel(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), M)
    assert len(fake.requests) == sent  # nothing left the process after the first 403


def test_a_new_process_starts_clean(no_network: None) -> None:
    fake = fake_with_market()
    read, _ = clients(fake)
    fake.fail_next[w.GET_BOOK] = [429]
    with pytest.raises(PrismReadError):
        read.get_book(M)
    assert read.refusal.refused
    read2, orders2 = clients(fake)  # a restart builds new clients
    assert not read2.refusal.refused and not orders2.refusal.refused
    assert read2.get_markets()


def test_make_venue_shares_one_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    ag, _, orders = _quoting_agent(tmp_path, monkeypatch)
    assert ag.ex.orders.refusal is orders.refusal


class _CountingChain:
    def __init__(self, status: str = "SUCCESS", raises: bool = False) -> None:
        self.calls: list[str] = []
        self.status, self.raises = status, raises

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        self.calls.append(intent)
        if self.raises:
            raise RuntimeError("hedera down")
        return TxResult(tx=TxId("0.0.1-1-1" if self.status == "SUCCESS" else ""), status=self.status)  # type: ignore[arg-type]


@pytest.mark.parametrize(("status", "raises"), [("SUCCESS", False), ("UNKNOWN", False), ("SUCCESS", True)])
def test_after_a_refusal_step1_goes_once_per_open_order_and_prism_gets_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, raises: bool, no_network: None) -> None:
    ag, fake, orders = _quoting_agent(tmp_path, monkeypatch)
    chain = _CountingChain(status, raises)
    orders._chain = chain  # type: ignore[assignment]
    ag.tick(NOW)  # two legs placed
    placed = [p.tx_id for p in fake.places]
    assert len(placed) == 2 and chain.calls == []
    fake.fail_next[w.GET_BOOK] = [403]
    ag.tick(NOW)  # refused: HALTED venue_refused, step 1 once for each open order
    assert _states(tmp_path) == ["venue_refused"]
    assert sorted(chain.calls) == sorted(placed)
    sent = len(fake.requests)
    for _ in range(3):
        ag.tick(NOW)
    assert sorted(chain.calls) == sorted(placed)  # no second step 1, whatever the first result was
    assert len(fake.requests) == sent  # zero Prism HTTP calls after the refusal
    assert fake.cancels == []  # no step 2


def test_cancel_after_refusal_sends_neither_step(no_network: None) -> None:
    fake = fake_with_market()
    _read, orders = clients(fake)
    chain = _CountingChain()
    orders._chain = chain  # type: ignore[assignment]
    orders.refusal.observe("/x", 403)
    sent = len(fake.requests)
    with pytest.raises(VenueRefused):
        orders.cancel(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), M)
    assert chain.calls == [] and len(fake.requests) == sent


@pytest.mark.parametrize(("status", "raises"), [("UNKNOWN", False), ("SUCCESS", True)])
def test_step1_attempted_by_a_normal_cancel_is_not_repeated_after_a_refusal(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, raises: bool, no_network: None) -> None:
    """No retry after an unknown step 1: tick N cancels (step 1 UNKNOWN or raising), tick N+1 gets a 403."""
    ag, fake, orders = _quoting_agent(tmp_path, monkeypatch)
    chain = _CountingChain(status, raises)
    orders._chain = chain  # type: ignore[assignment]
    ag.tick(NOW)
    first, second = (p.tx_id for p in fake.places)
    ag.ex.cancel_intents([IntentId(first)])  # a normal cancel: step 1 goes, result unknown (an error is UNKNOWN)
    assert chain.calls.count(first) == 1
    fake.fail_next[w.GET_BOOK] = [403]
    ag.tick(NOW)
    for _ in range(3):
        ag.tick(NOW)
    assert chain.calls.count(first) == 1  # zero further step-1 calls for it
    assert chain.calls.count(second) == 1  # the other open order still gets its one try



def test_rearm_request_while_refused_gets_the_restart_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             no_network: None) -> None:
    from mercatrix.store import StoreEvent

    ag, fake, _ = _quoting_agent(tmp_path, monkeypatch)
    fake.fail_next[w.CREATE_INTENT] = [429]
    ag.tick(NOW)
    assert _states(tmp_path) == ["venue_refused"]
    ag.store.append(StoreEvent("rearm_request", NOW, {"request_id": "rq-1", "ack": "operator says go"}))
    sent = len(fake.requests)
    ag.tick(NOW)
    (applied,) = [e.data for e in ag.store.events("request_applied") if e.data.get("request_id") == "rq-1"]
    assert "restart the agent" in str(applied["result"]) and str(applied["result"]).startswith("refused")
    assert _states(tmp_path) == ["venue_refused"]  # still HALTED, no rearm record
    assert len(fake.requests) == sent  # and still nothing sent to Prism
    ag.tick(NOW)
    assert len([e for e in ag.store.events("request_applied") if e.data.get("request_id") == "rq-1"]) == 1
