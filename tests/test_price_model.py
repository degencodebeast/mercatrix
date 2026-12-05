"""R54 EWMA vol and R117 digital price model (pure math, no network)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from mercatrix.feeds.model import YEAR_S, EwmaVol, digital_prob

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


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
