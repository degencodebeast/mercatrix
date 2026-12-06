"""Ticket 30 item 2: step 2 of a cancel goes only after the mirror shows the on-chain cancel (step 1). The agent
never waits inside a tick: the order stays PENDING_CANCEL (exposure counted) and later ticks check once each."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_chain_writes import ACCT, PRISM, USDC, _signer
from test_live_startup import _agent_on
from test_tick import ApproveAll, HoldAll, Proceed, QuoteStrategy
from venue_fakes import NOW, M, clients, fake_with_market

from mercatrix import ops
from mercatrix import review as review_mod
from mercatrix.domain import IntentId, Micros, OrderState, Shares, TxId, Usd
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.venue import prism_wire as w
from mercatrix.venue.chain import HieroChain
from mercatrix.venue.fake import FakeChain, FakePrism
from mercatrix.venue.prism_orders import STEP2_WAIT
from mercatrix.venue.prism_read import StubPrismRead

TICK_NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
INTENT = IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")


def _placed(chain: FakeChain):  # type: ignore[no-untyped-def]
    fake = fake_with_market()
    _, orders = clients(fake, chain=chain)
    x = orders.new_intent_id(NOW)
    orders.place(x, M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    return fake, orders, x


def test_step2_is_not_sent_before_the_mirror_shows_the_cancel(no_network: None) -> None:
    chain = FakeChain(mirror_lag_checks=2)
    fake, orders, x = _placed(chain)
    r = orders.cancel(x)
    assert (r.status, r.reason) == ("UNKNOWN", STEP2_WAIT)
    assert chain.cancelled == [x] and fake.cancels == [] and w.CANCEL_INTENT not in fake.requests
    assert orders.awaiting_step2() == [x]
    assert orders.finish_cancel(x) is None and fake.cancels == []  # second check: still not shown
    done = orders.finish_cancel(x)  # third check: shown
    assert done is not None and done.status == "ACCEPTED" and fake.cancels == [x]
    assert orders.awaiting_step2() == [] and chain.cancelled == [x]  # step 1 once


def test_a_failing_mirror_read_is_not_seen_yet_never_a_send(no_network: None) -> None:
    class Broken(FakeChain):
        def authorization_canceled(self, intent: IntentId, step1_tx: TxId) -> bool:
            raise httpx.ReadTimeout("mirror slow")

    fake, orders, x = _placed(Broken())
    assert orders.cancel(x).reason == STEP2_WAIT
    assert orders.finish_cancel(x) is None and fake.cancels == []


def test_finish_cancel_sends_nothing_after_a_refusal(no_network: None) -> None:
    fake, orders, x = _placed(FakeChain(mirror_lag_checks=1))
    assert orders.cancel(x).reason == STEP2_WAIT
    orders.refusal.observe("/x", 403)
    assert orders.finish_cancel(x) is None and fake.cancels == []


# --- the mirror reader ---------------------------------------------------------------------------------


def _hiero(handler: Any) -> HieroChain:
    signer, _ = _signer()
    return HieroChain("mainnet", ACCT, "https://mirror.invalid", USDC, PRISM, Usd(4.0), signer, 5.0,
                      transport=httpx.MockTransport(handler), client_factory=lambda: None)  # type: ignore[arg-type,return-value]


TX = TxId(f"{ACCT}@1796400000.123456789")
HEX = INTENT.replace("-", "")


TOPIC0 = "0x198e8911cca8847883fa59f7db0c62b3f9bac9ef1d18338d972a3e891a7c5e28"


def _log(topic0: str = TOPIC0, intent_hex: str = HEX) -> dict[str, Any]:
    return {"address": "0x0000000000000000000000000000000000a6f747", "data": "0x",
            "topics": [topic0, "0x" + "0" * 24 + "a9a9ed8b5f4ab426074fddf012f7fffb4df3f9ec", "0x" + intent_hex.rjust(64, "0")]}


def _result(result: str = "SUCCESS", logs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"result": result, "status": "0x1", "logs": logs if logs is not None else [_log()]}


def test_mirror_reader_asks_for_the_step1_tx_and_finds_the_intent() -> None:
    seen: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        return httpx.Response(200, json=_result())

    assert _hiero(handler).authorization_canceled(INTENT, TX) is True
    assert seen == [("GET", f"/api/v1/contracts/results/{ACCT}-1796400000-123456789")]


@pytest.mark.parametrize("resp", [
    httpx.Response(404, json={"_status": {"messages": [{"message": "Not found"}]}}),  # not indexed yet
    httpx.Response(500), httpx.Response(429), httpx.Response(403),
    httpx.Response(200, json=_result(result="CONTRACT_REVERT_EXECUTED")),
    httpx.Response(200, json=_result(logs=[])),  # a result without the event
    httpx.Response(200, json=_result(logs=[{"data": "0x" + "00" * 32, "topics": ["0x" + "11" * 32]}])),  # another id
    httpx.Response(200, json=_result(logs=[_log(topic0="0x" + "ab" * 32)])),  # another event
    httpx.Response(200, json=_result(logs=[_log(intent_hex="01a24987c72f70be9ba5af4aac598da4")])),  # another txId
    httpx.Response(200, json=_result(logs=[{"data": "0x" + HEX.rjust(64, "0"), "topics": [TOPIC0, "0x" + "0" * 64]}])),  # id only in data
    httpx.Response(200, content=b"not json"),
    httpx.Response(200, json=["not", "an", "object"]),
])
def test_mirror_reader_says_not_seen_for_everything_else(resp: httpx.Response) -> None:
    assert _hiero(lambda r: resp).authorization_canceled(INTENT, TX) is False


def test_mirror_reader_transport_error_propagates_and_missing_tx_is_not_seen(no_network: None) -> None:
    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=req)

    with pytest.raises(httpx.ConnectError):  # a transport error propagates: the poll counts it and stops the tick
        _hiero(boom).authorization_canceled(INTENT, TX)
    calls: list[str] = []
    assert _hiero(lambda r: calls.append("x") or httpx.Response(200, json=_result())).authorization_canceled(
        INTENT, TxId("")) is False and calls == []  # no step-1 tx known: no read


# --- the agent never waits in a tick ---------------------------------------------------------------------


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chain: FakeChain):  # type: ignore[no-untyped-def]
    fake = FakePrism(upstream=StubPrismRead())
    ag, orders = _agent_on(fake, tmp_path, monkeypatch, live=False)
    ag.startup()
    ag.strategy = QuoteStrategy()
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    orders._chain = chain  # type: ignore[assignment]
    ag.tick(TICK_NOW)
    ag.step_clock = [TICK_NOW]  # type: ignore[attr-defined]  # the executor's clock: _tick moves it 6 s per tick
    ag.ex.clock = lambda: ag.step_clock[0]  # type: ignore[attr-defined]
    ag.strategy = HoldAll()  # later ticks only observe: any cancel below is the one under test
    return ag, fake, orders


def _tick(ag: Any) -> None:
    """One more tick, 6 s after the last (longer than the mirror read gap of 5 s)."""
    ag.step_clock[0] = ag.step_clock[0] + timedelta(seconds=6)
    ag.tick(ag.step_clock[0])


def test_agent_sends_step2_on_a_later_tick_once_the_mirror_shows_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     no_network: None) -> None:
    chain = FakeChain(mirror_lag_checks=2)
    ag, fake, _ = _agent(tmp_path, monkeypatch, chain)
    first = IntentId(fake.places[0].tx_id)
    slept: list[float] = []
    ag.ex.sleep = lambda s: slept.append(s)  # type: ignore[method-assign]
    ag.ex.cancel_intents([first])  # step 1 goes; the mirror does not show it yet
    assert chain.cancelled == [first] and fake.cancels == []
    assert ag.ledger.order(first).state == OrderState.PENDING_CANCEL
    exposure = ag.ledger.view().exposure(M)
    _tick(ag)  # check 2 of the mirror: still not shown
    assert fake.cancels == [] and ag.ledger.view().exposure(M) == exposure
    _tick(ag)  # check 3: shown: step 2 goes in this tick
    assert fake.cancels == [first] and chain.cancelled == [first]
    assert ag.ledger.order(first).state == OrderState.PENDING_CANCEL  # not final: the book must still drop it
    assert ag.ledger.view().exposure(M) == exposure  # exposure stays counted
    _tick(ag)
    _tick(ag)
    assert fake.cancels == [first]  # exactly one step 2, one step 1 (R134: no second cancel)
    assert chain.mirror_checks[first] == 3  # one check per tick, then none once seen
    assert slept == []  # no wait inside any tick


def test_a_tick_makes_one_mirror_check_per_waiting_order_and_no_sleep(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch,
                                                                      no_network: None) -> None:
    chain = FakeChain(mirror_lag_checks=10**6)  # never shows
    ag, fake, _ = _agent(tmp_path, monkeypatch, chain)
    ids = [IntentId(p.tx_id) for p in fake.places]
    ag.ex.sleep = lambda s: pytest.fail("a tick must not sleep")  # type: ignore[method-assign]
    ag.ex.cancel_intents(ids)
    before = dict(chain.mirror_checks)
    _tick(ag)
    _tick(ag)
    for i in ids:
        assert chain.mirror_checks[i] == before[i] + 2  # one GET per order per tick, no loop
    assert fake.cancels == [] and sorted(chain.cancelled) == sorted(ids)


# --- ops canary: may block, capped -----------------------------------------------------------------------


def _canary(lag: int, tmp_path: Path, cap: float = 60.0) -> tuple[list[str], list[float], FakePrism, Any]:
    from conftest import PAPER_POLICY
    from test_live_startup import _rt
    from venue_fakes import order, throwaway_signer

    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    fake.seed(M, [order("01a21f85-7676-7505-957a-962e3c1ac61c", "BUY_YES", 520_000)])
    signer = throwaway_signer()
    chain = FakeChain(signer=signer, account_id="0.0.1001", mirror_lag_checks=lag)
    read, orders = clients(fake, signer, chain=chain)
    lines: list[str] = []
    slept: list[float] = []
    ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders, out=lines.append,
                   now=NOW, sleep=slept.append, wait_cap_s=cap)
    return lines, slept, fake, chain


def test_canary_waits_for_the_mirror_then_sends_step2(tmp_path: Path, no_network: None) -> None:
    lines, slept, fake, chain = _canary(3, tmp_path)
    text = "\n".join(lines)
    assert text.count("cancel waiting") == 3 and "step 2 after" in text and "cancel ACCEPTED" in text
    assert len(fake.cancels) == 1 and len(chain.cancelled) == 1 and sum(slept) <= 60


def test_canary_gives_up_at_the_cap_and_prints_why(tmp_path: Path, no_network: None) -> None:
    lines, slept, fake, _ = _canary(10**6, tmp_path, cap=9.0)
    text = "\n".join(lines)
    assert "cancel gave up waiting 9 s: the on-chain cancel is not on the mirror; step 2 not sent" in text
    assert sum(slept) == 9.0 and fake.cancels == []


def test_the_real_b6_mirror_reply() -> None:
    """The saved public mirror reply of a real cancelAuthorization (two logs: EVM alias and long-zero address)."""
    import json

    real = json.loads((Path(__file__).parent / "fixtures" / "mirror_authorization_canceled.json").read_text())
    ours = IntentId("01a24987-c72f-70be-9ba5-af4aac598da4")
    chain = _hiero(lambda r: httpx.Response(200, json=real))
    assert chain.authorization_canceled(ours, TX) is True
    assert chain.authorization_canceled(IntentId("01a24987-c72f-70be-9ba5-af4aac598da5"), TX) is False  # other txId
    other = json.loads(json.dumps(real))
    for lg in other["logs"]:
        lg["topics"][0] = "0x" + "00" * 32  # other event
    assert _hiero(lambda r: httpx.Response(200, json=other)).authorization_canceled(ours, TX) is False


# --- fix 4b: cheap when the mirror is slow or down ---------------------------------------------------------


class _DownMirror(FakeChain):
    calls: int = 0

    def authorization_canceled(self, intent: IntentId, step1_tx: TxId) -> bool:
        self.calls += 1
        raise httpx.ReadTimeout("mirror down")


def test_mirror_down_costs_one_slow_read_per_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  no_network: None) -> None:
    from test_executor import quote

    from mercatrix.walking_path import WALKING_MARKET

    chain = _DownMirror()
    ag, fake, _ = _agent(tmp_path, monkeypatch, chain)
    ag.ex.apply(quote(410_000, 590_000, market=WALKING_MARKET))  # more orders
    ids = [IntentId(p.tx_id) for p in fake.places]
    assert len(ids) >= 3  # three waiting orders at least
    ag.ex.cancel_intents(ids)  # step 1 for each; every first mirror check times out
    assert fake.cancels == [] and chain.calls >= 1
    ag.ex.poll_step2_waits()
    calls = chain.calls
    for _ in range(3):
        _tick(ag)
        assert chain.calls == calls + 1  # exactly one (slow) read this tick: the other orders wait for the next
        calls = chain.calls
    assert fake.cancels == []  # a failing mirror is never a send


def test_a_tick_reads_the_mirror_for_one_intent_at_most_every_five_seconds(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch,
                                                                           no_network: None) -> None:
    chain = FakeChain(mirror_lag_checks=10**6)
    ag, fake, _ = _agent(tmp_path, monkeypatch, chain)
    first = IntentId(fake.places[0].tx_id)
    ag.ex.cancel_intents([first])
    base = chain.mirror_checks[first]
    ag.ex.poll_step2_waits()  # the first poll reads
    after_first = chain.mirror_checks[first]
    assert after_first == base + 1
    ag.ex.poll_step2_waits()  # same instant: throttled
    ag.step_clock[0] += timedelta(seconds=4)  # type: ignore[attr-defined]
    ag.ex.poll_step2_waits()  # 4 s later: still throttled
    assert chain.mirror_checks[first] == after_first
    ag.step_clock[0] += timedelta(seconds=1)  # type: ignore[attr-defined]
    ag.ex.poll_step2_waits()  # 5 s: reads again
    assert chain.mirror_checks[first] == after_first + 1


def test_mirror_path_pads_the_nanos_to_nine_digits() -> None:
    """A tx id whose nanos print short (leading zeros dropped) must still give the mirror's 9-digit form."""
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        return httpx.Response(200, json=_result())

    chain = _hiero(handler)
    assert chain.authorization_canceled(INTENT, TxId(f"{ACCT}@1796400000.4567")) is True
    assert chain.authorization_canceled(INTENT, TxId(f"{ACCT}@1796400000.123456789")) is True
    assert seen == [f"/api/v1/contracts/results/{ACCT}-1796400000-000004567",
                    f"/api/v1/contracts/results/{ACCT}-1796400000-123456789"]


def test_the_real_b6b_eight_digit_nanos_tx_id_gets_the_nine_digit_mirror_path() -> None:
    """[E] B6b printed the step-1 tx id as ...@1796532450.12553930 (8 digits: 12553930 ns); the mirror form pads to 9."""
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        return httpx.Response(200, json=_result())

    assert _hiero(handler).authorization_canceled(INTENT, TxId("0.0.10976519@1796532450.12553930")) is True
    assert seen == ["/api/v1/contracts/results/0.0.10976519-1796532450-012553930"]
