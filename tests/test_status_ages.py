"""Ticket 25 item 10 (agent part): /status carries the age of each price source and the loss today, from state the agent
already holds (the FeedHub's last good quotes; the loss the tick already folded). Optional fields at the END of Status."""

from __future__ import annotations

import dataclasses
import inspect
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from identity_fakes import walking_dated_key
from test_tick import NOW, _build, use_hold_strategy
from walking_feeds import use_recorded_feeds

from mercatrix.domain import Prob, RefKey, RefQuote, Status, Usd
from mercatrix.feeds.chainlink import ChainlinkSpot
from mercatrix.feeds.deribit import DeribitFeed
from mercatrix.feeds.hub import FeedHub, _Slot
from mercatrix.feeds.kalshi import KalshiFeed
from mercatrix.feeds.polymarket import PolymarketFeed
from mercatrix.feeds.saucerswap import SaucerSwapSpot


def test_status_new_fields_are_last_and_optional() -> None:
    fields = dataclasses.fields(Status)
    assert [f.name for f in fields[-5:-3]] == ["source_ages_s", "loss_today_usd"]  # tickets 26 and 32 added three more after them
    assert all(f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING for f in fields[-5:])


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


# --- a display field must never stop a tick (controller guard) -----------------------------------------------------

def _quote(venue: str, read_at: object) -> RefQuote:
    return RefQuote(key=RefKey(venue, "m", None), yes_prob=Prob(0.5), depth_usd=Usd(1.0), read_at=read_at,  # type: ignore[arg-type]
                    venue_ts=None, ts_source="local")


def _bad_slots(hub: FeedHub) -> None:
    hub._slots[RefKey("kalshi", "m", None)] = _Slot(quote=_quote("kalshi", datetime(2026, 12, 5, 12, 0, 0)))  # no tzinfo
    hub._slots[RefKey("price_model:SAUCE", "m", None)] = _Slot(quote=_quote("price_model:SAUCE", None))


def test_source_ages_skips_a_bad_slot_and_never_raises() -> None:
    hub = FeedHub([])
    hub._slots[RefKey("polymarket", "m", None)] = _Slot(quote=_quote("polymarket", NOW - timedelta(seconds=4)))
    _bad_slots(hub)
    assert hub.source_ages(NOW) == {"polymarket": 4.0}


def test_a_tick_with_a_bad_slot_decides_the_same(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    use_recorded_feeds(monkeypatch)
    use_hold_strategy(monkeypatch)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain = _build(tmp_path / "a")
    plain.startup()
    want = [(d.market, d.kind, d.code) for d in plain.tick(NOW)]
    bad = _build(tmp_path / "b")
    bad.startup()
    _bad_slots(bad.feeds)
    got = [(d.market, d.kind, d.code) for d in bad.tick(NOW)]
    assert got == want
    ages = next(iter(bad.store.events("status"))).data["source_ages_s"]
    assert "deribit" in ages and "kalshi" not in ages and "price_model:SAUCE" not in ages


@pytest.mark.parametrize("cls", [ChainlinkSpot, DeribitFeed, KalshiFeed, PolymarketFeed, SaucerSwapSpot])
def test_every_feed_adapter_reads_with_a_timezone_aware_clock(cls: type) -> None:
    """The age is `now - read_at`: a naive read time would raise. Price model quotes take their spot source's read_at."""
    default = inspect.signature(cls.__init__).parameters["clock"].default
    assert default().tzinfo is not None
