"""R54 EWMA vol and R117 digital price model (pure math, no network)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds.hub import FeedError, FeedHub
from mercatrix.feeds.keys import dated_key, strike_text
from mercatrix.feeds.model import YEAR_S, EwmaVol, digital_prob
from mercatrix.feeds.price_model import PriceModelFeed
from mercatrix.feeds.spot import SpotRead
from mercatrix.policy import Policy

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _vol() -> EwmaVol:
    return EwmaVol(sigma0=0.7, halflife_s=3600.0, floor=0.05)


def mkey(asset: str, strike: float, target: datetime) -> RefKey:
    """The key the Identity check builds for a price model reference: strike and target time."""
    return dated_key(RefKey(f"price_model:{asset}", f"{asset}-USD", strike_text(strike)), target)  # type: ignore[arg-type]


def test_price_model_digital() -> None:
    # S=K=100, sigma=0.5, T=1y: d2 = -0.25, N(-0.25) = 0.4012937...
    assert digital_prob(100.0, 100.0, 0.5, 1.0) == pytest.approx(0.4012937, abs=1e-6)
    # S=110, K=100, sigma=0.4, T=0.25y: d2 = 0.3274..., N(d2) = 0.6467463...
    d2 = (math.log(1.1) - 0.4**2 * 0.25 / 2) / (0.4 * 0.5)
    assert digital_prob(110.0, 100.0, 0.4, 0.25) == pytest.approx(0.5 * math.erfc(-d2 / math.sqrt(2)), abs=1e-9)
    assert digital_prob(110.0, 100.0, 0.4, 0.25) == pytest.approx(0.6467463, abs=1e-6)
    assert digital_prob(1000.0, 1.0, 0.5, 0.1) > 0.999999  # S >> K -> near 1
    assert digital_prob(1.0, 1000.0, 0.5, 0.1) < 1e-6  # S << K -> near 0


def test_price_model_digital_step_at_zero_time() -> None:
    assert digital_prob(101.0, 100.0, 0.5, 0.0) == 1.0
    assert digital_prob(100.0, 100.0, 0.5, 0.0) == 1.0  # at or above counts
    assert digital_prob(99.0, 100.0, 0.5, 0.0) == 0.0
    assert digital_prob(101.0, 100.0, 0.5, -1.0) == 1.0  # past target: step


def test_price_model_digital_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        digital_prob(0.0, 100.0, 0.5, 1.0)
    with pytest.raises(ValueError):
        digital_prob(100.0, -1.0, 0.5, 1.0)


def test_ewma_zero_changes_and_elapsed() -> None:
    v = EwmaVol(sigma0=1.0, halflife_s=100.0, floor=0.0)
    v.update(10.0, T0)
    assert v.sigma == pytest.approx(1.0)  # first point gives no return
    # A zero price change is kept: variance decays, sigma falls.
    v.update(10.0, T0 + timedelta(seconds=100))
    assert v.sigma == pytest.approx(math.sqrt(0.5) * 1.0)
    # Same timestamp again is not a new observation: no change.
    before = v.sigma
    v.update(11.0, T0 + timedelta(seconds=100))
    assert v.sigma == before
    # A return is scaled by elapsed time: rate = r^2 / dt.
    a = EwmaVol(sigma0=0.05, halflife_s=100.0, floor=0.0)
    b = EwmaVol(sigma0=0.05, halflife_s=100.0, floor=0.0)
    for x, dt in ((a, 10), (b, 1000)):
        x.update(10.0, T0)
        x.update(10.0 * math.e**0.01, T0 + timedelta(seconds=dt))
    assert a.sigma > b.sigma  # same move over longer time = lower vol
    decay = 0.5 ** (10 / 100)
    expect = math.sqrt((decay * 0.05**2 / YEAR_S + (1 - decay) * 0.01**2 / 10) * YEAR_S)
    assert a.sigma == pytest.approx(expect)


def test_ewma_floor() -> None:
    v = EwmaVol(sigma0=1.0, halflife_s=1.0, floor=0.2)
    v.update(5.0, T0)
    for i in range(1, 50):
        v.update(5.0, T0 + timedelta(seconds=10 * i))
    assert v.sigma == 0.2


# --- PriceModelFeed (R117 wiring) ---


class FakeSpot:
    def __init__(self, price: float = 0.2) -> None:
        self.price = price
        self.now = T0
        self.venue_ts: datetime | None = T0
        self.fail = False

    def read(self) -> SpotRead:
        if self.fail:
            raise FeedError("spot down")
        return SpotRead(self.price, self.now, self.venue_ts, "venue" if self.venue_ts else "local")


def hbar_req(strike: float = 0.25, days: float = 10.0) -> RefRequest:
    target = T0 + timedelta(days=days)
    return RefRequest(mkey("HBAR", strike, target), target, strike)


def test_price_model_feed_quote_matches_digital() -> None:
    spot = FakeSpot(0.2)
    vol = EwmaVol(sigma0=0.8, halflife_s=3600.0, floor=0.0)
    feed = PriceModelFeed("HBAR", spot, vol)
    feed.refresh()
    q = feed.quote(hbar_req())
    assert q.yes_prob == pytest.approx(digital_prob(0.2, 0.25, 0.8, 10 * 86400 / YEAR_S), abs=1e-12)
    assert q.ts_source == "venue" and q.venue_ts == T0 and q.read_at == T0


def test_price_model_one_instance_per_asset_distinct_venues() -> None:
    a, b = PriceModelFeed("HBAR", FakeSpot(), _vol()), PriceModelFeed("SAUCE", FakeSpot(), _vol())
    assert (a.venue, b.venue) == ("price_model:HBAR", "price_model:SAUCE")
    assert a.markets()[0].key.venue == "price_model:HBAR"
    with pytest.raises(FeedError):
        a.refresh()
        a.quote(RefRequest(mkey("SAUCE", 1.0, T0), T0, 1.0))


def test_price_model_errors() -> None:
    feed = PriceModelFeed("HBAR", FakeSpot(), _vol())
    with pytest.raises(FeedError):
        feed.quote(hbar_req())  # no read yet
    feed.refresh()
    with pytest.raises(FeedError):
        feed.quote(RefRequest(hbar_req().key, T0 + timedelta(days=1), None))
    bad = FakeSpot()
    bad.fail = True
    with pytest.raises(FeedError):
        PriceModelFeed("HBAR", bad, _vol()).refresh()


def test_price_model_frozen_spot_time_goes_stale_through_hub() -> None:
    spot = FakeSpot()
    hub = FeedHub([PriceModelFeed("HBAR", spot, _vol())])
    req = hbar_req()
    hub.poll([req])
    spot.now = T0 + timedelta(seconds=1300)  # venue time unchanged; Chainlink window is 1200 s (R126)
    hub.poll([req])
    assert hub.is_stale(req.key, spot.now, Policy(mode="PAPER"))


def test_price_model_vol_learns_from_spot_moves() -> None:
    spot = FakeSpot(0.20)
    feed = PriceModelFeed("HBAR", spot, EwmaVol(sigma0=0.2, halflife_s=60.0, floor=0.0))
    feed.refresh()
    s0 = feed.vol.sigma
    spot.price, spot.now, spot.venue_ts = 0.22, T0 + timedelta(seconds=60), T0 + timedelta(seconds=60)
    feed.refresh()
    assert feed.vol.sigma > s0


def test_price_model_quote_carries_model_u() -> None:
    from mercatrix.feeds.price_model import CHAINLINK_LAG_FRAC, SAUCE_CLOSE_FRAC, VOL_BAND
    for asset, frac in (("HBAR", CHAINLINK_LAG_FRAC), ("SAUCE", SAUCE_CLOSE_FRAC)):
        feed = PriceModelFeed(asset, FakeSpot(0.2), EwmaVol(sigma0=0.8, halflife_s=3600.0, floor=0.0))  # type: ignore[arg-type]
        feed.refresh()
        target = T0 + timedelta(days=10)
        q = feed.quote(RefRequest(mkey(asset, 0.25, target), target, 0.25))
        t = 10 * 86400 / YEAR_S
        band = abs(digital_prob(0.2, 0.25, VOL_BAND[0], t) - digital_prob(0.2, 0.25, VOL_BAND[1], t)) / 2
        lag = max(abs(digital_prob(0.2 * (1 + s * frac), 0.25, 0.8, t) - digital_prob(0.2, 0.25, 0.8, t))
                  for s in (-1, 1))
        assert q.model_u is not None
        assert q.model_u == pytest.approx(min(0.5, band + lag), abs=1e-12)
        assert band > 0 and lag > 0  # both terms present, no age term (no dependence on read age)


def test_model_u_near_expiry_finite() -> None:
    for asset in ("HBAR", "SAUCE"):
        feed = PriceModelFeed(asset, FakeSpot(0.2), _vol())  # type: ignore[arg-type]
        feed.refresh()
        target = T0 + timedelta(seconds=60)
        q = feed.quote(RefRequest(mkey(asset, 0.2, target), target, 0.2))  # spot at the strike, T = 60 s
        assert q.model_u is not None and math.isfinite(q.model_u) and 0.0 <= q.model_u <= 0.5


def test_strike_text_matches_identity_key() -> None:
    from mercatrix.feeds.keys import strike_text
    for x in (0.05, 60000, 59999.99, 0.123456789):
        assert strike_text(x) == f"{x:.10g}"
    assert strike_text(59999.99) == "59999.99"


def test_price_model_key_carries_target_time() -> None:
    feed = PriceModelFeed("HBAR", FakeSpot(0.2), EwmaVol(sigma0=0.8, halflife_s=3600.0, floor=0.05))
    feed.refresh()
    t1, t2 = T0 + timedelta(days=10), T0 + timedelta(days=20)
    assert feed.quote(RefRequest(mkey("HBAR", 0.25, t1), t1, 0.25)).key == mkey("HBAR", 0.25, t1)
    with pytest.raises(FeedError):  # an undated key could hand one date's quote to another market
        feed.quote(RefRequest(RefKey("price_model:HBAR", "HBAR-USD", "0.25"), t1, 0.25))
    with pytest.raises(FeedError):  # a key dated for another target time
        feed.quote(RefRequest(mkey("HBAR", 0.25, t2), t1, 0.25))
