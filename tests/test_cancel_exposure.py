"""Ticket 28 item 5: step 1 of a cancel done (the on-chain authorization is gone), step 2 not confirmed. Until Prism's
`live` is proven, such an order stays EXPOSED for risk: its resting cost counts against the caps in every
non-final outcome of step 2, and is released only when the book no longer shows it."""

from __future__ import annotations

from pathlib import Path

import pytest
from ledger_helpers import M, at, bo, new_ledger, place, reconcile, state_of

from mercatrix.domain import IntentId, OrderState, SubmitResult

RESTING = 4 * 0.45  # 4 shares at 45c


@pytest.mark.parametrize(("status", "state"), [
    ("UNKNOWN", OrderState.PENDING_CANCEL),   # step 2 answered grpc-status 2 or timed out
    ("ACCEPTED", OrderState.PENDING_CANCEL),  # an ack is not final (R23)
    ("REJECTED", OrderState.OPEN),            # step 2 refused (403, 4xx) or not sent: back to OPEN, still resting
])
def test_step2_not_confirmed_keeps_the_exposure(tmp_path: Path, status: str, state: OrderState) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", size=4.0)
    assert led.view().exposure(M) == pytest.approx(RESTING)
    i = IntentId("i-1")
    led.before_cancel(i, at(1))
    led.on_cancel_result(i, SubmitResult(i, None, status, reason="http=200 grpc-status=2"), at(2))  # type: ignore[arg-type]
    assert state_of(led, "i-1") == state
    assert led.view().exposure(M) == pytest.approx(RESTING)  # not released by the cancel result


def test_exposure_is_released_only_when_the_book_no_longer_shows_it(tmp_path: Path) -> None:
    led, _ = new_ledger(tmp_path)
    place(led, "i-1", size=4.0)
    i = IntentId("i-1")
    led.before_cancel(i, at(1))
    led.on_cancel_result(i, SubmitResult(i, None, "UNKNOWN", reason="ReadTimeout"), at(2))
    reconcile(led, at(10), {M: (bo("i-1", size=4.0),)})  # the book still shows it
    assert led.view().exposure(M) == pytest.approx(RESTING)
    reconcile(led, at(20), {M: ()})  # one read without it
    assert led.view().exposure(M) == pytest.approx(RESTING)
    reconcile(led, at(30), {M: (bo("i-1", size=4.0),)})  # shown again: the miss count restarts
    reconcile(led, at(40), {M: ()})
    assert led.view().exposure(M) == pytest.approx(RESTING)
    reconcile(led, at(50), {M: ()})  # gone_after_missed_reads (2) good reads without it
    assert led.view().exposure(M) == pytest.approx(0.0)
