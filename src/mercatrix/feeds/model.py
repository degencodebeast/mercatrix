"""Pure math for the Price model (R54, R117). No I/O, no clock."""

from __future__ import annotations

import math
from datetime import datetime

YEAR_S = 365.0 * 24 * 3600


def digital_prob(spot: float, strike: float, sigma: float, t_years: float) -> float:
    """P(S_T >= K) = N(d2), d2 = (ln(S/K) - sigma^2 T / 2) / (sigma sqrt(T)), zero drift (R117).

    When T <= 0 or sigma <= 0 the answer is the step: 1 if S >= K ("at or above"), else 0.
    """
    if spot <= 0.0 or strike <= 0.0:
        raise ValueError("spot and strike must be positive")
    if t_years <= 0.0 or sigma <= 0.0:
        return 1.0 if spot >= strike else 0.0
    d2 = (math.log(spot / strike) - sigma * sigma * t_years / 2.0) / (sigma * math.sqrt(t_years))
    return 0.5 * math.erfc(-d2 / math.sqrt(2.0))


class EwmaVol:
    """R54: EWMA of the variance rate. Zero price changes are kept; each return is divided by the
    elapsed time (rate = r^2 / dt), and the decay uses the elapsed time (half-life in seconds).
    """

    def __init__(self, sigma0: float = 1.0, halflife_s: float = 3600.0, floor: float = 0.05) -> None:
        if sigma0 <= 0.0 or halflife_s <= 0.0 or floor < 0.0:
            raise ValueError("ewma: sigma0 and half-life must be positive, floor not negative")
        self._rate = sigma0 * sigma0 / YEAR_S  # variance per second
        self._halflife_s = halflife_s
        self._floor = floor
        self._last: tuple[float, datetime] | None = None

    def update(self, price: float, ts: datetime) -> None:
        if price <= 0.0:
            return
        if self._last is not None:
            prev_price, prev_ts = self._last
            dt = (ts - prev_ts).total_seconds()
            if dt <= 0.0:
                return  # not a new observation
            r = math.log(price / prev_price)
            decay = 0.5 ** (dt / self._halflife_s)
            self._rate = decay * self._rate + (1.0 - decay) * (r * r / dt)
        self._last = (price, ts)

    @property
    def sigma(self) -> float:
        """Annualized volatility, never below the floor."""
        return max(self._floor, math.sqrt(self._rate * YEAR_S))
