"""Ticket 30 item 4: `ops cancel --market --intent --yes` on the same fixed cancel path as the canary, against
FakePrism and FakeChain only."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import PAPER_POLICY
from test_live_startup import _rt
from venue_fakes import NOW, SEED, M, clients, fake_with_market, order, throwaway_signer

from mercatrix import ops
from mercatrix.domain import IntentId, Micros, Shares
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.venue.fake import FakeChain, FakePrism

FOREIGN = "01a21f85-7676-7505-957a-962e3c1ac61c"


def _run(tmp_path: Path, intent: str | None, yes: bool = True, lag: int = 0, foreign: bool = False,
         place: bool = True) -> tuple[list[str], FakePrism, FakeChain, IntentId, list[float]]:
    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    if foreign:
        fake.seed(M, [order(FOREIGN, "BUY_YES", 520_000, owner=SEED)])
    signer = throwaway_signer()
    chain = FakeChain(signer=signer, account_id="0.0.1001", mirror_lag_checks=lag)
    read, orders = clients(fake, signer, chain=chain)
    own = orders.new_intent_id(NOW)
    if place:
        orders.place(own, M, "BUY_YES", Micros(400_000), Shares(2_500_000))
    lines: list[str] = []
    slept: list[float] = []
    target = IntentId(intent if intent is not None else own)
    ops.ops_cancel(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, target, yes, read=read, orders=orders,
                   out=lines.append, sleep=slept.append)
    return lines, fake, chain, own, slept


def test_cancel_our_own_order_prints_the_canary_evidence(tmp_path: Path, no_network: None) -> None:
    lines, fake, chain, own, _ = _run(tmp_path, None)
    text = "\n".join(lines)
    assert f"cancel ACCEPTED intent {own}" in text and "cancel step 1 tx: 0.0." in text
    assert fake.cancels == [own] and chain.cancelled == [own] and fake.state(own) == "CANCELED"


def test_cancel_waits_for_the_mirror_like_the_canary(tmp_path: Path, no_network: None) -> None:
    lines, fake, _, own, slept = _run(tmp_path, None, lag=2)
    text = "\n".join(lines)
    assert text.count("cancel waiting") == 2 and "step 2 after" in text and fake.cancels == [own]
    assert len(slept) == 2


def test_refuses_without_yes_and_sends_nothing(tmp_path: Path, no_network: None) -> None:
    with pytest.raises(ops.OpsRefused, match="--yes"):
        _run(tmp_path, None, yes=False)


def test_refuses_an_order_that_is_not_on_the_book(tmp_path: Path, no_network: None) -> None:
    with pytest.raises(ops.OpsRefused, match="not on the book"):
        _run(tmp_path, FOREIGN, place=False)


def test_refuses_a_foreign_order_and_sends_nothing(tmp_path: Path, no_network: None) -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    fake = fake_with_market()
    fake.seed(M, [order(FOREIGN, "BUY_YES", 520_000, owner=SEED)])
    signer = throwaway_signer()
    chain = FakeChain(signer=signer, account_id="0.0.1001")
    read, orders = clients(fake, signer, chain=chain)
    with pytest.raises(ops.OpsRefused, match="another account"):
        ops.ops_cancel(_rt(tmp_path, "PAPER"), p, Secrets(role="kit"), M, IntentId(FOREIGN), True, read=read,
                       orders=orders, out=lambda s: None)
    assert fake.cancels == [] and chain.cancelled == []


def test_cli_cancel_parses_and_refuses_without_yes(capsys: pytest.CaptureFixture[str],
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from mercatrix import runtime

    def no_runtime(role: str) -> None:
        raise runtime.ConfigMissing("no config in this test")

    monkeypatch.setattr(runtime, "load_runtime", no_runtime)
    assert ops.main(["cancel", "--market", "m", "--intent", FOREIGN]) == 2
    assert "refused" in capsys.readouterr().err
