"""Ticket 25 item 10 (agent part): /status carries the age of each price source and the loss today, from state the agent
already holds (the FeedHub's last good quotes; the loss the tick already folded). Optional fields at the END of Status."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from identity_fakes import walking_dated_key
from test_tick import NOW, _build, use_hold_strategy
from walking_feeds import use_recorded_feeds

from mercatrix.domain import Status


def test_status_new_fields_are_last_and_optional() -> None:
    fields = dataclasses.fields(Status)
    assert [f.name for f in fields[-2:]] == ["source_ages_s", "loss_today_usd"]
    assert all(f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING for f in fields[-4:])


def test_tick_status_has_source_ages_and_loss_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    ag = _build(tmp_path)
    ag.startup()
    ag.tick(NOW)
    data = next(iter(ag.store.events("status"))).data
    q = ag.feeds.latest(walking_dated_key())
    assert q is not None
    assert data["source_ages_s"][q.key.venue] == pytest.approx((NOW - q.read_at).total_seconds(), abs=0.1)
    assert data["loss_today_usd"] == 0.0  # no fills: the daily loss the tick folded
