"""FeedHub: owns the latest RefQuote per RefKey. One writer: agent tick. Lane 2, ticket 7."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

import httpx

from mercatrix.domain import RefKey, RefMarket, RefQuote, RefRequest, RefVenue

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from mercatrix.feeds.model import EwmaVol
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig


class FeedError(Exception):
    """A failed reference read; counts as stale."""


class ReferenceFeed(Protocol):
    venue: RefVenue

    def refresh(self) -> None: ...  # one network read per poll; raises FeedError on failure
    def markets(self) -> Sequence[RefMarket]: ...
    def quote(self, req: RefRequest) -> RefQuote: ...  # from the last refresh; raises FeedError


@dataclass
class _Slot:
    quote: RefQuote | None = None
    failed: bool = False
    changed_at: datetime | None = None  # local time at which the venue time last moved


class FeedHub:
    """Polls each feed once per tick, keeps the last good quote per key and judges staleness (R30, R53)."""

    def __init__(self, feeds: Sequence[ReferenceFeed]) -> None:
        self._feeds = tuple(feeds)
        self._slots: dict[RefKey, _Slot] = {}
        self._age_warned: set[str] = set()

    def markets(self) -> Sequence[RefMarket]:
        out: list[RefMarket] = []
        for feed in self._feeds:
            out.extend(feed.markets())
        return out

    def poll(self, needed: Iterable[RefRequest]) -> None:
        by_venue: dict[str, list[RefRequest]] = {}
        for req in needed:
            by_venue.setdefault(req.key.venue, []).append(req)
        for venue, reqs in by_venue.items():
            feed = next((f for f in self._feeds if f.venue == venue), None)
            if feed is None:
                for req in reqs:
                    self._slots.setdefault(req.key, _Slot()).failed = True
                continue
            try:
                feed.refresh()
            except FeedError:
                for req in reqs:
                    self._slots.setdefault(req.key, _Slot()).failed = True
                continue
            for req in reqs:
                slot = self._slots.setdefault(req.key, _Slot())
                try:
                    q = feed.quote(req)
                except FeedError:
                    slot.failed = True
                    continue
                slot.failed = False
                if slot.quote is None or q.venue_ts != slot.quote.venue_ts or slot.changed_at is None:
                    slot.changed_at = q.read_at
                slot.quote = q

    def read_failed(self, key: RefKey) -> bool:
        """The last poll of this key failed, or it was never read (the last good quote may still be there)."""
        slot = self._slots.get(key)
        return slot is None or slot.failed or slot.quote is None

    def source_ages(self, now: datetime) -> dict[str, float]:
        """Seconds since the last good read of each price source (venue), the freshest quote of that venue. Kept state
        only. A display field: it never raises. A slot whose read time cannot be used is skipped (logged once per venue)."""
        ages: dict[str, float] = {}
        for key, slot in self._slots.items():
            if slot.quote is None:
                continue
            try:
                age = round(max(0.0, (now - slot.quote.read_at).total_seconds()), 1)
            except (TypeError, ValueError, AttributeError):
                if key.venue not in self._age_warned:
                    self._age_warned.add(key.venue)
                    log.warning("source age skipped: unusable read time for %s", key.venue)
                continue
            ages[key.venue] = min(age, ages.get(key.venue, age))
        return ages

    def ref_prices(self) -> dict[str, dict[str, object]]:
        """The newest good quote of each venue, for /status (ticket 26): its YES probability, market and read time. Kept
        state only, no read. A display field: it never raises; a slot with an unusable read time is skipped."""
        from mercatrix.records import iso_utc

        newest: dict[str, tuple[datetime, RefQuote]] = {}
        for key, slot in self._slots.items():
            q = slot.quote
            if q is None:
                continue
            try:
                at = q.read_at
                if at.tzinfo is None:
                    continue
                if key.venue not in newest or at > newest[key.venue][0]:
                    newest[key.venue] = (at, q)
            except (TypeError, ValueError, AttributeError):
                continue
        out: dict[str, dict[str, object]] = {}
        for venue, (at, q) in newest.items():
            try:
                out[venue] = {"yes_prob": float(q.yes_prob), "market": q.key.market, "read_at": iso_utc(at)}
            except (TypeError, ValueError, AttributeError):
                continue
        return out

    def latest(self, key: RefKey) -> RefQuote | None:
        slot = self._slots.get(key)
        return slot.quote if slot else None

    def is_stale(self, key: RefKey, now: datetime, p: Policy) -> bool:
        """R30/R53/R126. The window is the venue's own; the test is strict "older than".
        venue time: no NEW venue time for longer than the window, or a failed read (stale at once).
        local time: the last good read is older than the window."""
        slot = self._slots.get(key)
        if slot is None or slot.quote is None:
            return True
        window = stale_window_s(key.venue, p)
        q = slot.quote
        if q.ts_source == "venue":
            if slot.failed or slot.changed_at is None:
                return True
            return (now - slot.changed_at).total_seconds() > window
        return (now - q.read_at).total_seconds() > window


def stale_window_s(venue: str, p: Policy) -> float:
    """R126: a Price model quote uses its spot source's window (HBAR: Chainlink, SAUCE: SaucerSwap)."""
    windows = {
        "deribit": p.stale_deribit_s,
        "polymarket": p.stale_polymarket_s,
        "price_model:HBAR": p.stale_chainlink_s,
        "price_model:SAUCE": p.stale_saucerswap_s,
    }
    return windows.get(venue, p.stale_reference_s)


def _vol(p: Policy) -> EwmaVol:
    from mercatrix.feeds.model import EwmaVol

    return EwmaVol(sigma0=p.ewma_sigma0, halflife_s=p.ewma_half_life_s, floor=p.ewma_floor)


def make_feeds(p: Policy, rt: RuntimeConfig, transport: httpx.BaseTransport | None = None) -> FeedHub:
    """Real read-only feeds. `transport` is for tests (httpx.MockTransport); None uses the network."""
    from mercatrix.feeds._http import deadline_transport
    from mercatrix.feeds.chainlink import ChainlinkSpot
    from mercatrix.feeds.deribit import DeribitFeed
    from mercatrix.feeds.kalshi import KalshiFeed
    from mercatrix.feeds.polymarket import PolymarketFeed
    from mercatrix.feeds.price_model import PriceModelFeed
    from mercatrix.feeds.saucerswap import SaucerSwapSpot

    client = httpx.Client(transport=transport if transport is not None else deadline_transport(),
                          timeout=p.net_timeout_s)
    return FeedHub([
        DeribitFeed(client, p.net_timeout_s),
        PriceModelFeed("HBAR", ChainlinkSpot(client, p.net_timeout_s), _vol(p)),
        PriceModelFeed("SAUCE", SaucerSwapSpot(client, p.net_timeout_s), _vol(p)),
        PolymarketFeed(client, p.net_timeout_s, metadata_refresh=p.metadata_refresh,
                       max_ref_spread=p.max_ref_spread),
        KalshiFeed(client, p.net_timeout_s, metadata_refresh=p.metadata_refresh, max_ref_spread=p.max_ref_spread),
    ])
