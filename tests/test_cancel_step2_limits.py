"""Ticket 30 item 3: the NOT-YET reply is re-sent at most once per tick and six times in all, then a HALT; any
other refusal of step 2 is never re-sent (ticket 28 rule B); a 403 or 429 is the venue_refused flag's; step 1 is
sent at most twice per intent (the mirror is read before a re-send)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from test_cancel_step2_wait import _agent, _placed, _tick
from test_tick import _records
from venue_fakes import NOW, M, clients, fake_with_market

from mercatrix.domain import IntentId, TxId, TxResult
from mercatrix.venue import prism_wire as w
from mercatrix.venue.fake import FakeChain
from mercatrix.venue.prism_orders import (
    STEP1_LIMIT,
    STEP2_NOTYET,
    STEP2_NOTYET_MAX,
    STEP2_REFUSED,
    classify_with_reason,
    is_not_yet,
)

# The B6b reply as Prism sent it (HTTP 200, grpc-status 2): the txId in it is a plausible 32-hex stand-in.
NOT_YET = ("on-chain cancellation is required for txId 01a24987c72f70be9ba5af4aac598da4: authorization is still "
           "active on-chain; approve cancelAuthorization and wait for confirmation before removing the order")
# What ticket 28's printer showed for it: our scrubber replaced the txId.
PRINTED = ("http=200 grpc-status=2 grpc-message=on-chain cancellation is required for txId [redacted]: authorization "
           "is still active on-chain; approve cancelAuthorization and wait for confirmation before removing the order")


def _reason(status: int, msg: str) -> str | None:
    return classify_with_reason(httpx.Response(200, content=w.grpc_body(b"", status=status, message=msg)))[2]


def test_the_b6b_reply_is_not_yet_and_the_kept_reason_is_the_printed_line() -> None:
    assert _reason(2, NOT_YET) == PRINTED  # the txId became [redacted], nothing else changed
    assert is_not_yet(PRINTED) is True


def test_the_b6b_reply_is_not_yet_and_nothing_else_is() -> None:
    assert is_not_yet(_reason(2, NOT_YET)) is True
    assert is_not_yet(_reason(2, "authorization is still active")) is False  # the phrase must be whole
    assert is_not_yet(_reason(2, "reworded: the authorization is still active on-chain, wait")) is True
    assert is_not_yet(_reason(2, "Authorization IS STILL ACTIVE on-chain")) is True  # the case does not matter
    assert is_not_yet(_reason(2, "the cancel is still active on-chain")) is False  # not the authorization
    assert is_not_yet(_reason(2, "internal error")) is False  # grpc 2 without the phrase
    assert is_not_yet(_reason(3, NOT_YET)) is False  # the phrase with another status
    assert is_not_yet(_reason(13, NOT_YET)) is False
    assert is_not_yet(classify_with_reason(httpx.Response(400))[2]) is False
    assert is_not_yet(None) is False
    hdr = httpx.Response(200, content=b"", headers={"grpc-status": "2", "grpc-message": NOT_YET.replace(" ", "%20")})
    assert is_not_yet(classify_with_reason(hdr)[2]) is True  # trailers-only form


def test_not_yet_is_sent_six_times_at_most_then_stopped_with_a_halt(no_network: None) -> None:
    fake, orders, x = _placed(FakeChain())
    fake.cancel_error = (2, NOT_YET)
    first = orders.cancel(x)
    assert first.status == "UNKNOWN" and is_not_yet(first.reason) and len(fake.cancels) == 1
    again = orders.cancel(x)  # a plain cancel never adds a send: the tick poll owns the re-send
    assert again.reason == STEP2_NOTYET and len(fake.cancels) == 1
    for n in range(2, STEP2_NOTYET_MAX + 1):
        assert orders.awaiting_step2() == [x] and orders.take_halts() == []
        r = orders.finish_cancel(x)
        assert r is not None and is_not_yet(r.reason) and len(fake.cancels) == n
    assert orders.awaiting_step2() == []  # the sixth NOT-YET stopped it
    (halt,) = orders.take_halts()
    assert halt[0] == x and "not confirmed on-chain after 6 sends" in halt[1]
    assert orders.finish_cancel(x) is None and orders.cancel(x).reason == STEP2_REFUSED
    assert len(fake.cancels) == 6 and orders.take_halts() == []  # six sends in all, one HALT


def test_not_yet_then_accepted_clears_the_state(no_network: None) -> None:
    fake, orders, x = _placed(FakeChain())
    fake.cancel_error = (2, NOT_YET)
    orders.cancel(x)
    orders.finish_cancel(x)
    fake.cancel_error = None
    done = orders.finish_cancel(x)
    assert done is not None and done.status == "ACCEPTED" and fake.state(x) == "CANCELED"
    assert orders.awaiting_step2() == [] and orders.take_halts() == []


@pytest.mark.parametrize("fault", [
    ("http", 400), ("http", 404), ("http", 422), ("grpc", 3), ("grpc", 5), ("grpc", 7), ("grpc", 16),
])
def test_any_other_refusal_is_never_re_sent_and_halts(fault: tuple[str, int], no_network: None) -> None:
    kind, code = fault
    fake, orders, x = _placed(FakeChain())
    if kind == "http":
        fake.fail_next[w.CANCEL_INTENT] = [code]
    else:
        fake.cancel_error = (code, "denied")
    r = orders.cancel(x)
    assert r.status == "REJECTED" and fake.requests.count(w.CANCEL_INTENT) == 1
    (halt,) = orders.take_halts()
    assert "was refused" in halt[1] and "not re-sent" in halt[1]
    for _ in range(3):
        assert orders.cancel(x).reason == STEP2_REFUSED and orders.finish_cancel(x) is None
    assert fake.requests.count(w.CANCEL_INTENT) == 1 and orders.take_halts() == []


def test_a_std_error_such_as_unknown_order_is_not_a_stop(no_network: None) -> None:
    fake = fake_with_market()
    _, orders = clients(fake)
    r = orders.cancel(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"), M)  # FakePrism: unknown tx_id (std error 5)
    assert r.status == "REJECTED" and orders.take_halts() == []


@pytest.mark.parametrize("code", [403, 429])
def test_403_and_429_are_the_venue_flag_not_a_second_halt(code: int, no_network: None) -> None:
    fake, orders, x = _placed(FakeChain())
    fake.fail_next[w.CANCEL_INTENT] = [code]
    r = orders.cancel(x)
    assert r.status == "REJECTED" and orders.refusal.refused and orders.take_halts() == []


def test_503_on_step2_keeps_todays_handling(no_network: None) -> None:
    fake, orders, x = _placed(FakeChain())
    fake.fail_next[w.CANCEL_INTENT] = [503]
    r = orders.cancel(x)
    assert r.status == "UNKNOWN" and orders.take_halts() == [] and orders.awaiting_step2() == []
    assert orders.cancel(x).status == "ACCEPTED"  # an R106 resend still works


# --- step 1: at most two sends, the mirror first ----------------------------------------------------------


class _UnknownChain(FakeChain):
    """Step 1 always answers UNKNOWN (an error while waiting for the receipt); `seen` is what the mirror shows."""

    seen: bool = False
    sends: int = 0

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        self.sends += 1
        return TxResult(tx=TxId(f"0.0.1001@1796400000.{self.sends:09d}"), status="UNKNOWN")

    def authorization_canceled(self, intent: IntentId, step1_tx: TxId) -> bool:
        self.mirror_checks[intent] = self.mirror_checks.get(intent, 0) + 1
        return self.seen


def test_step1_unknown_then_one_resend_then_halt_with_mirror_read_first(no_network: None) -> None:
    chain = _UnknownChain()
    fake, orders, x = _placed(chain)
    assert orders.cancel(x).reason == "chain step 1 UNKNOWN" and chain.sends == 1
    assert chain.mirror_checks.get(x, 0) == 0  # the first send needs no check
    assert orders.cancel(x).reason == "chain step 1 UNKNOWN" and chain.sends == 2  # mirror absent: ONE re-send
    assert chain.mirror_checks[x] == 1  # read before the re-send
    third = orders.cancel(x)
    assert chain.sends == 2 and third.reason == STEP1_LIMIT  # never a third
    assert chain.mirror_checks[x] == 3  # both step-1 txs checked again first
    (halt,) = orders.take_halts()
    assert "step 1 sent 2 times" in halt[1]
    assert orders.cancel(x).reason == STEP1_LIMIT and chain.sends == 2 and fake.cancels == []


def test_step1_unknown_but_the_mirror_shows_it_skips_the_resend_and_sends_step2(no_network: None) -> None:
    chain = _UnknownChain()
    fake, orders, x = _placed(chain)
    assert orders.cancel(x).status == "UNKNOWN" and chain.sends == 1
    chain.seen = True  # the first send did reach consensus
    r = orders.cancel(x)
    assert chain.sends == 1 and r.status == "ACCEPTED" and fake.cancels == [x]  # no second step 1


def test_step1_failed_receipt_may_be_retried_once_without_a_mirror_read(no_network: None) -> None:
    class Failing(FakeChain):
        def cancel_authorization(self, intent: IntentId) -> TxResult:
            self.mirror_checks["sends"] = self.mirror_checks.get("sends", 0) + 1
            return TxResult(tx=TxId(""), status="FAILED")

    chain = Failing()
    _, orders, x = _placed(chain)
    assert orders.cancel(x).status == "REJECTED" and orders.cancel(x).status == "REJECTED"
    assert orders.cancel(x).reason == STEP1_LIMIT and chain.mirror_checks["sends"] == 2  # never more than two


# --- the agent --------------------------------------------------------------------------------------------


def test_agent_not_yet_one_send_per_tick_then_halted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     no_network: None) -> None:
    ag, fake, _ = _agent(tmp_path, monkeypatch, FakeChain())
    first = IntentId(fake.places[0].tx_id)
    fake.cancel_error = (2, NOT_YET)
    ag.ex.sleep = lambda s: pytest.fail("a tick must not sleep")  # type: ignore[method-assign]
    ag.ex.cancel_intents([first])
    seen = [len(fake.cancels)]
    for _ in range(8):
        _tick(ag)
        seen.append(len(fake.cancels))
    assert seen[:7] == [1, 2, 3, 4, 5, 6, 6]  # +1 per tick, six in all
    assert seen[-1] == 6
    states = [r.get("cz") for r in _records(tmp_path) if r["k"] == "state"]
    assert states == ["reconcile_mismatch"]


def test_agent_4xx_on_step2_is_not_re_sent_across_ticks_and_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                  no_network: None) -> None:
    ag, fake, _ = _agent(tmp_path, monkeypatch, FakeChain())
    first = IntentId(fake.places[0].tx_id)
    fake.fail_next[w.CANCEL_INTENT] = [400]
    ag.ex.cancel_intents([first])
    for _ in range(3):
        _tick(ag)
    assert fake.requests.count(w.CANCEL_INTENT) == 1  # no second step-2 send
    assert [r.get("cz") for r in _records(tmp_path) if r["k"] == "state"] == ["reconcile_mismatch"]


# --- the canary ------------------------------------------------------------------------------------------


def test_canary_stops_on_the_sixth_not_yet(tmp_path: Path, no_network: None) -> None:
    from conftest import PAPER_POLICY
    from test_live_startup import _rt
    from venue_fakes import order, throwaway_signer

    from mercatrix import ops
    from mercatrix.policy import load_policy
    from mercatrix.secrets import Secrets

    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    fake.seed(M, [order("01a21f85-7676-7505-957a-962e3c1ac61c", "BUY_YES", 520_000)])
    fake.cancel_error = (2, NOT_YET)
    signer = throwaway_signer()
    chain = FakeChain(signer=signer, account_id="0.0.1001")
    read, orders = clients(fake, signer, chain=chain)
    lines: list[str] = []
    ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read, orders=orders,
                   out=lines.append, now=NOW, sleep=lambda s: None)
    text = "\n".join(lines)
    assert len(fake.cancels) == 6 and "cancel stopped:" in text and "not confirmed on-chain after 6 sends" in text


def test_a_hard_ceiling_of_twelve_step2_sends_for_any_status_then_one_halt(no_network: None) -> None:
    from mercatrix.venue.prism_orders import STEP2_SEND_MAX

    assert STEP2_SEND_MAX == 12
    fake, orders, x = _placed(FakeChain())
    fake.fail_next[w.CANCEL_INTENT] = [503] * 40  # UNKNOWN every time: no other rule ever stops it
    for _ in range(STEP2_SEND_MAX):
        assert orders.cancel(x).status == "UNKNOWN" and orders.take_halts() == []
    assert fake.requests.count(w.CANCEL_INTENT) == 12
    last = orders.cancel(x)  # the 13th is not sent
    assert last.reason == STEP2_REFUSED and fake.requests.count(w.CANCEL_INTENT) == 12
    (halt,) = orders.take_halts()
    assert "12 sends" in halt[1]
    for _ in range(3):
        orders.cancel(x)
        assert orders.finish_cancel(x) is None
    assert fake.requests.count(w.CANCEL_INTENT) == 12 and orders.take_halts() == []  # one HALT in all


def test_the_ceiling_never_loosens_the_earlier_rules(no_network: None) -> None:
    """The 12-send ceiling is a backstop: NOT-YET still stops at 6 sends, another 4xx still gets 0 re-sends."""
    from mercatrix.venue.prism_orders import STEP2_SEND_MAX

    assert STEP2_NOTYET_MAX < STEP2_SEND_MAX
    fake, orders, x = _placed(FakeChain())
    fake.cancel_error = (2, NOT_YET)
    orders.cancel(x)
    while orders.awaiting_step2():
        orders.finish_cancel(x)
    assert len(fake.cancels) == STEP2_NOTYET_MAX  # stopped at 6, not 12
    assert orders.take_halts()[0][0] == x

    fake2, orders2, y = _placed(FakeChain())
    fake2.fail_next[w.CANCEL_INTENT] = [400]
    assert orders2.cancel(y).status == "REJECTED"
    for _ in range(STEP2_SEND_MAX + 3):
        orders2.cancel(y)
        orders2.finish_cancel(y)
    assert fake2.requests.count(w.CANCEL_INTENT) == 1  # 0 re-sends
    assert len(orders2.take_halts()) == 1
