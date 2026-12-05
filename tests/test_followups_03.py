"""Ticket 15, follow-ups from the 03 gate: each test kills a mutant the gate reviewers left alive.

R9 signer approve shape, R24 fallbacks (UNKNOWN, never REJECTED), R11/R12 bounds, R115 ops exit codes and the
canary SUCCESS rule, the wire decoder's paused-market skip. Test-only: nothing here changes product code."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hiero_sdk_python import PrivateKey
from hiero_sdk_python.hapi.services import basic_types_pb2 as bt
from hiero_sdk_python.hapi.services import crypto_approve_allowance_pb2 as ca
from hiero_sdk_python.hapi.services import transaction_pb2
from test_executor import places, quote, rig
from venue_fakes import ALLOW, NOW, OWN_ACCOUNT, M, clients, fake_with_market, order

from mercatrix import ops
from mercatrix.domain import (
    Book,
    DecisionKind,
    IntentId,
    MarketId,
    Micros,
    OrderState,
    Shares,
    Side,
    SubmitResult,
    TxResult,
    Usd,
)
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.venue import prism_wire as w
from mercatrix.venue.chain import approve_body
from mercatrix.venue.prism_orders import OrderNotSent
from mercatrix.venue.signer import AllowlistSigner, SignRefused, SignRequest

USDC = ALLOW["token_approve_usdc"]
PRISM = ALLOW["contract_call_prism"]
CAP = Usd(4.0)


# --- R9: an approve body carries exactly one token allowance and nothing else ----------------


def _signer() -> AllowlistSigner:
    key = PrivateKey.generate("ed25519").to_string_der()  # throwaway, made here
    return AllowlistSigner(Secrets(role="agent", hedera_operator_key=key), dict(ALLOW), CAP,  # type: ignore[arg-type]
                           account_id=OWN_ACCOUNT)


def _acct(num: int) -> bt.AccountID:
    return bt.AccountID(shardNum=0, realmNum=0, accountNum=num)


def _approve_with(extra: Callable[[ca.CryptoApproveAllowanceTransactionBody], None]) -> bytes:
    body = transaction_pb2.TransactionBody.FromString(approve_body(USDC, OWN_ACCOUNT, PRISM, 4_000_000))
    extra(body.cryptoApproveAllowance)
    return body.SerializeToString()


def _add_hbar_allowance(a: ca.CryptoApproveAllowanceTransactionBody) -> None:
    a.cryptoAllowances.add(owner=_acct(1001), spender=_acct(666), amount=100_000_000)


def _add_nft_allowance(a: ca.CryptoApproveAllowanceTransactionBody) -> None:
    a.nftAllowances.add(tokenId=bt.TokenID(tokenNum=777), owner=_acct(1001), spender=_acct(666),
                        approved_for_all=None)


def _add_second_token_allowance(a: ca.CryptoApproveAllowanceTransactionBody) -> None:
    a.tokenAllowances.add(tokenId=bt.TokenID(tokenNum=456858), owner=_acct(1001), spender=_acct(666), amount=1)


def _drop_token_allowance(a: ca.CryptoApproveAllowanceTransactionBody) -> None:
    del a.tokenAllowances[:]


@pytest.mark.parametrize("extra", [_add_hbar_allowance, _add_nft_allowance, _add_second_token_allowance,
                                   _drop_token_allowance],
                         ids=["extra_hbar", "extra_nft", "second_token_allowance", "no_token_allowance"])
def test_approve_with_extra_allowance_refused(extra: Callable[[ca.CryptoApproveAllowanceTransactionBody], None]
                                              ) -> None:
    """R9: the approve body that carries an HBAR or NFT allowance next to the USDC one is refused, so a cap-sized
    approve cannot hide a second spend right (signer.py, the `exactly one token allowance` check)."""
    body = _approve_with(extra)
    with pytest.raises(SignRefused, match="exactly one token allowance"):
        _signer().sign(SignRequest("token_approve_usdc", USDC, body, CAP))


def test_approve_plain_body_still_signs() -> None:
    """Control: the same body without an extra allowance passes, so the refusals above come from the extra."""
    body = _approve_with(lambda a: None)
    assert _signer().sign(SignRequest("token_approve_usdc", USDC, body, CAP))


# --- R24: a generic failure after the request may have left is UNKNOWN, never REJECTED -------


def test_place_generic_exception_is_unknown_not_rejected(tmp_path: Path, no_network: None) -> None:
    """R24: an unexpected error in `place` leaves the order UNKNOWN_SUBMIT (it may rest); only OrderNotSent is a
    REJECTED, because nothing left the process."""
    r = rig(tmp_path)

    def boom(*a: object, **k: object) -> SubmitResult:
        raise RuntimeError("transport died after the request left")

    r.orders.place = boom  # type: ignore[method-assign]
    d = quote(400_000, 600_000)
    out = r.ex.apply(d)
    assert [x.status for x in out] == ["UNKNOWN"]
    (o,) = r.ledger.view().orders
    assert o.state == OrderState.UNKNOWN_SUBMIT
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code) == (DecisionKind.HOLD, "leg_unknown")


def test_place_order_not_sent_is_rejected(tmp_path: Path, no_network: None) -> None:
    """Control for the test above: OrderNotSent is the one exception that is a known reject."""
    r = rig(tmp_path)

    def refuse(*a: object, **k: object) -> SubmitResult:
        raise OrderNotSent("nothing was built")

    r.orders.place = refuse  # type: ignore[method-assign]
    d = quote(400_000, 600_000)
    out = r.ex.apply(d)
    assert [x.status for x in out] == ["REJECTED"]
    assert r.ledger.order(out[0].intent).state == OrderState.FAILED  # type: ignore[arg-type]
    assert r.ex.as_sent(d).code == "leg_rejected"


def _two_open(tmp_path: Path) -> tuple[object, list[IntentId]]:
    r = rig(tmp_path)
    r.ex.apply(quote(400_000, 600_000))
    ids = [o.intent for o in r.ledger.view().orders]
    assert len(ids) == 2 and all(r.ledger.order(i).state == OrderState.OPEN for i in ids)
    return r, ids


def test_cancel_generic_exception_stays_pending_not_reopened(tmp_path: Path, no_network: None) -> None:
    """R24 for cancels: an unexpected error in `cancel` is UNKNOWN, so the order stays PENDING_CANCEL (the cancel
    may have landed). A REJECTED result would reopen it to OPEN (R15) and the next tick would think it rests."""
    r, ids = _two_open(tmp_path)

    def boom(*a: object, **k: object) -> SubmitResult:
        raise RuntimeError("transport died after the cancel left")

    r.orders.cancel = boom  # type: ignore[attr-defined]
    r.ex.cancel_intents(ids)  # type: ignore[attr-defined]
    assert [r.ledger.order(i).state for i in ids] == [OrderState.PENDING_CANCEL] * 2  # type: ignore[attr-defined]


def test_cancel_order_not_sent_reopens(tmp_path: Path, no_network: None) -> None:
    """Control: OrderNotSent on a cancel is a known reject, so the order goes back to OPEN (R15)."""
    r, ids = _two_open(tmp_path)

    def refuse(*a: object, **k: object) -> SubmitResult:
        raise OrderNotSent("nothing was built")

    r.orders.cancel = refuse  # type: ignore[attr-defined]
    r.ex.cancel_intents(ids)  # type: ignore[attr-defined]
    assert [r.ledger.order(i).state for i in ids] == [OrderState.OPEN] * 2  # type: ignore[attr-defined]


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_interrupt_in_first_place_cancels_in_flight_and_reraises(tmp_path: Path, exc: type[BaseException],
                                                                 no_network: None) -> None:
    """R24 BaseException path: an interrupt inside the FIRST place cancels that in-flight leg by id, then the
    interrupt goes on (the process stops, it is not swallowed)."""
    r = rig(tmp_path)
    real = r.orders.place

    def place(*a: object) -> SubmitResult:
        real(*a)  # type: ignore[arg-type]  # the request left and the venue holds the order
        raise exc

    r.orders.place = place  # type: ignore[method-assign]
    with pytest.raises(exc):
        r.ex.apply(quote(400_000, 600_000))
    sent = [p.tx_id for p in r.fake.places]
    assert len(sent) == 1 and r.fake.cancels == sent and r.fake.state(sent[0]) == "CANCELED"
    assert r.ex.take_halts() == []


def test_interrupt_with_failing_cancel_queues_halt(tmp_path: Path, no_network: None) -> None:
    """R24: when the interrupt's cancel fails too, a HALT `reconcile_mismatch` is queued and the interrupt still
    goes on."""
    r = rig(tmp_path)
    real = r.orders.place

    def place(*a: object) -> SubmitResult:
        real(*a)  # type: ignore[arg-type]
        raise KeyboardInterrupt

    r.orders.place = place  # type: ignore[method-assign]
    r.fake.fail_next[w.CANCEL_INTENT] = [503]  # the cancel is UNKNOWN
    with pytest.raises(KeyboardInterrupt):
        r.ex.apply(quote(400_000, 600_000))
    halts = r.ex.take_halts()
    assert [c for c, _ in halts] == ["reconcile_mismatch"] and "interrupted" in halts[0][1]


# --- R24 / R26: no market tick, no send -------------------------------------------------------


@pytest.mark.parametrize("tick", [None, 0, -10_000], ids=["none", "zero", "negative"])
def test_no_market_tick_sends_nothing(tmp_path: Path, tick: int | None, no_network: None) -> None:
    """A missing, zero or negative tick refuses the whole Decision with `no_market_tick`; nothing is sent."""
    r = rig(tmp_path)
    r.read.tick = lambda market: tick  # type: ignore[method-assign, assignment, misc]
    d = quote(400_000, 600_000)
    assert r.ex.apply(d) == [] and r.fake.places == [] and r.ledger.view().orders == ()
    sent = r.ex.as_sent(d)
    assert (sent.kind, sent.code) == (DecisionKind.HOLD, "no_market_tick")


def test_no_market_tick_for_unlisted_market(tmp_path: Path, no_network: None) -> None:
    """A market the cache does not list has no tick: refused `no_market_tick` (the cache answers None)."""
    r = rig(tmp_path)
    d = quote(400_000, 600_000, market=MarketId("not-listed"))
    assert r.ex.apply(d) == [] and r.fake.places == []
    assert r.ex.as_sent(d).code == "no_market_tick"


class _ListOnlyRead:
    """A read without a `tick` method: the executor falls back to the market list."""

    def __init__(self, inner: object, listed: bool) -> None:
        self.inner, self.listed = inner, listed

    def get_markets(self) -> list[object]:
        return list(self.inner.get_markets()) if self.listed else []  # type: ignore[attr-defined]

    def get_book(self, market: MarketId) -> Book:
        return self.inner.get_book(market)  # type: ignore[attr-defined, no-any-return]


@pytest.mark.parametrize("listed", [True, False])
def test_tick_fallback_through_market_list(tmp_path: Path, listed: bool, no_network: None) -> None:
    """Without a cached `tick`, the executor reads the market list: a listed market quotes, a missing one holds."""
    r = rig(tmp_path)
    r.ex.read = _ListOnlyRead(r.read, listed)  # type: ignore[assignment]
    d = quote(400_000, 600_000)
    out = r.ex.apply(d)
    if listed:
        assert [x.status for x in out] == ["ACCEPTED", "ACCEPTED"] and len(r.fake.places) == 2
    else:
        assert out == [] and r.fake.places == [] and r.ex.as_sent(d).code == "no_market_tick"


# --- R11: the minimum order size is USD 1, exactly -------------------------------------------


@pytest.mark.parametrize(("size", "sent"), [(0.999999, False), (1.0, True), (1.000001, True)])
def test_min_size_boundary(tmp_path: Path, size: float, sent: bool, no_network: None) -> None:
    """R11: USD 0.999999 is under the minimum (refused `below_min_size`); USD 1 and above is sent."""
    r = rig(tmp_path)
    d = quote(400_000, 600_000, size)
    out = r.ex.apply(d)
    if sent:
        assert len(out) == 2 and len(r.fake.places) == 2
    else:
        assert out == [] and r.fake.places == []
        assert r.ex.as_sent(d).code == "below_min_size"


# --- R12: the tick band edges -----------------------------------------------------------------


def test_band_edges_are_inside(tmp_path: Path, no_network: None) -> None:
    """R12: a bid at exactly one tick and an ask at exactly 1 - tick are inside the band and are sent."""
    r = rig(tmp_path)
    d = quote(10_000, 990_000)
    assert [x.status for x in r.ex.apply(d)] == ["ACCEPTED", "ACCEPTED"]
    assert places(r) == [(w.WIRE_SIDE_YES, 10_000), (w.WIRE_SIDE_NO, 990_000)]
    assert r.ex.as_sent(d) is d


@pytest.mark.parametrize(("bid", "ask", "rested"), [
    (0, 990_000, ("BUY_NO", 990_000)),  # one tick below the lower edge
    (10_000, 1_000_000, ("BUY_YES", 10_000)),  # one tick above the upper edge
])
def test_band_edge_outside_is_dropped_one_sided(tmp_path: Path, bid: int, ask: int, rested: tuple[str, int],
                                                no_network: None) -> None:
    r = rig(tmp_path)
    d = quote(bid, ask)
    out = r.ex.apply(d)
    assert len(out) == 1 and len(r.fake.places) == 1
    side = w.WIRE_SIDE_YES if rested[0] == "BUY_YES" else w.WIRE_SIDE_NO
    assert places(r) == [(side, rested[1])]
    assert r.ex.as_sent(d).code == "one_sided_outside_tick_band"


def test_band_with_a_wide_tick(tmp_path: Path, no_network: None) -> None:
    """The edge is one tick of THIS market: with a 5c tick, 5c and 95c are inside, 0 and 100c are outside."""
    fake = fake_with_market()
    fake.markets[0] = dataclasses.replace(fake.markets[0], tick=Micros(50_000))
    r = rig(tmp_path, fake)
    assert len(r.ex.apply(quote(50_000, 950_000))) == 2
    d = quote(0, 1_000_000)
    assert r.ex.apply(d) == [] and r.ex.as_sent(d).code == "outside_tick_band"


# --- R115: ops exit codes and the canary SUCCESS rule -----------------------------------------


def _patch_main(monkeypatch: pytest.MonkeyPatch, approve: object = None, canary: object = None) -> None:
    import mercatrix.policy as policy_mod
    import mercatrix.runtime as runtime_mod
    import mercatrix.secrets as secrets_mod

    monkeypatch.setattr(runtime_mod, "load_runtime", lambda role: type("RT", (), {"policy_path": "p", "mode": "PAPER"})())
    monkeypatch.setattr(policy_mod, "load_policy", lambda path: (object(), None))
    monkeypatch.setattr(secrets_mod, "load_secrets", lambda role, mode: Secrets(role="kit"))
    if approve is not None:
        monkeypatch.setattr(ops, "ops_approve", approve)
    if canary is not None:
        monkeypatch.setattr(ops, "ops_canary", canary)


@pytest.mark.parametrize(("status", "code"), [("SUCCESS", 0), ("FAILED", 1), ("UNKNOWN", 1)])
def test_ops_approve_exit_code(monkeypatch: pytest.MonkeyPatch, status: str, code: int) -> None:
    _patch_main(monkeypatch, approve=lambda *a, **k: TxResult(tx=None, status=status))  # type: ignore[arg-type]
    assert ops.main(["approve", "--usd", "4", "--yes"]) == code


@pytest.mark.parametrize(("status", "code"), [("SUCCESS", 0), ("FAILED", 1), ("UNKNOWN", 1)])
def test_ops_canary_exit_code(monkeypatch: pytest.MonkeyPatch, status: str, code: int) -> None:
    _patch_main(monkeypatch, canary=lambda *a, **k: (IntentId("i"), TxResult(tx=None, status=status)))  # type: ignore[arg-type]
    assert ops.main(["canary", "--market", "m", "--yes"]) == code


@pytest.mark.parametrize("cmd", ["approve", "canary"])
@pytest.mark.parametrize("exc_name", ["OpsRefused", "ConfigMissing", "SecretsMissing", "OrderNotSent", "ValueError"])
def test_ops_refusals_exit_2_and_say_why(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                         cmd: str, exc_name: str) -> None:
    from mercatrix.runtime import ConfigMissing
    from mercatrix.secrets import SecretsMissing

    exc = {"OpsRefused": ops.OpsRefused, "ConfigMissing": ConfigMissing, "SecretsMissing": SecretsMissing,
           "OrderNotSent": OrderNotSent, "ValueError": ValueError}[exc_name]

    def boom(*a: object, **k: object) -> object:
        raise exc("the reason text")

    _patch_main(monkeypatch, approve=boom, canary=boom)
    argv = ["approve", "--usd", "4", "--yes"] if cmd == "approve" else ["canary", "--market", "m", "--yes"]
    assert ops.main(argv) == 2
    assert "refused: the reason text" in capsys.readouterr().err


class _Orders:
    """A scripted order client: the canary sees the statuses we choose."""

    def __init__(self, place: str, cancel: str) -> None:
        self.statuses = {"place": place, "cancel": cancel}
        self.calls: list[str] = []

    def login(self) -> None:
        self.calls.append("login")

    def new_intent_id(self, now: datetime) -> IntentId:
        return w.new_uuid7(now)

    def place(self, intent: IntentId, market: MarketId, side: Side, price: Micros, size: Shares) -> SubmitResult:
        self.calls.append("place")
        return SubmitResult(intent=intent, tx=None, status=self.statuses["place"])  # type: ignore[arg-type]

    def cancel(self, intent: IntentId, market: MarketId | None = None) -> SubmitResult:
        self.calls.append("cancel")
        return SubmitResult(intent=intent, tx=None, status=self.statuses["cancel"])  # type: ignore[arg-type]


def _canary(tmp_path: Path, place: str, cancel: str, best_bid: int = 520_000) -> tuple[TxResult, _Orders]:
    from conftest import PAPER_POLICY
    from test_live_startup import _rt

    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    fake.seed(M, [order("seed-bid", "BUY_YES", best_bid)])
    read, _ = clients(fake)
    orders = _Orders(place, cancel)
    _, r = ops.ops_canary(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, True, read=read,
                          orders=orders, out=lambda s: None, now=NOW)  # type: ignore[arg-type]
    return r, orders


@pytest.mark.parametrize(("place", "cancel", "status", "calls"), [
    ("ACCEPTED", "ACCEPTED", "SUCCESS", ["login", "place", "cancel"]),
    ("ACCEPTED", "UNKNOWN", "UNKNOWN", ["login", "place", "cancel"]),
    ("ACCEPTED", "REJECTED", "UNKNOWN", ["login", "place", "cancel"]),
    ("UNKNOWN", "ACCEPTED", "UNKNOWN", ["login", "place", "cancel"]),  # the order may rest: still cancelled
    ("UNKNOWN", "UNKNOWN", "UNKNOWN", ["login", "place", "cancel"]),
    ("REJECTED", "ACCEPTED", "FAILED", ["login", "place"]),  # known not placed: nothing to cancel
])
def test_canary_success_only_when_both_accepted(tmp_path: Path, place: str, cancel: str, status: str,
                                                calls: list[str], no_network: None) -> None:
    """The canary is SUCCESS only when the place AND the cancel are both ACCEPTED; an unconfirmed one is never
    success; a REJECTED place is FAILED and sends no cancel."""
    r, orders = _canary(tmp_path, place, cancel)
    assert r.status == status and orders.calls == calls


@pytest.mark.parametrize(("best_bid", "ok"), [(30_000, True), (20_000, False)])
def test_canary_price_stays_inside_the_band(tmp_path: Path, best_bid: int, ok: bool, no_network: None) -> None:
    """Best bid 3 ticks -> price 1 tick (the band edge) is placed; best bid 2 ticks -> price 0 is refused."""
    if ok:
        r, _ = _canary(tmp_path, "ACCEPTED", "ACCEPTED", best_bid)
        assert r.status == "SUCCESS"
    else:
        with pytest.raises(ops.OpsRefused, match="inside the tick band"):
            _canary(tmp_path, "ACCEPTED", "ACCEPTED", best_bid)


# --- the wire decoder skips a paused market ---------------------------------------------------


def test_decode_markets_skips_paused_market() -> None:
    """GetMarkets: a market with is_paused (field 4) set is not listed; an open one beside it is."""
    closes = int(datetime(2026, 12, 16, tzinfo=UTC).timestamp())

    def market(mid: str, paused: bool) -> bytes:
        msg = w.enc_str(1, mid) + w.enc_str(3, "t") + (w.enc_int(4, 1) if paused else b"") + w.enc_str(11, "r") \
            + w.enc_int(12, closes)
        return w.enc_bytes(1, msg)

    body = market("open-one", False) + market("paused-one", True) + market("open-two", False)
    out = w.decode_markets(w.grpc_body(body), Micros(10_000))
    assert [m.market for m in out] == ["open-one", "open-two"]
