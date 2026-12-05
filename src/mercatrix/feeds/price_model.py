"""Price model feed (R117): digital P(S_T > K) = N(d2) from spot and EWMA sigma. Lane 2, ticket 7."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

from mercatrix.domain import Prob, RefKey, RefMarket, RefQuote, RefRequest, RefVenue, Usd
from mercatrix.feeds._http import parsing
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.keys import TARGET_SEP, strike_text, target_text
from mercatrix.feeds.model import YEAR_S, EwmaVol, digital_prob
from mercatrix.feeds.spot import SpotFeed, SpotRead

_SOURCE_TEXT = {
    "HBAR": "the Chainlink HBAR/USD data feed on Hedera mainnet",
    "SAUCE": "the SaucerSwap SAUCE/USD price",
}


# [I] uncalibrated priors for the model's own u (R117); the age term is added by the pricer, not here.
VOL_BAND = (0.6, 1.0)  # annualized sigma range the vol-band term spans
CHAINLINK_LAG_FRAC = 0.0045  # HBAR: Chainlink lags spot by about 0.45% (deviation threshold, research/03)
SAUCE_CLOSE_FRAC = 0.01  # SAUCE: thin pool, the 5-minute candle close can sit about 1% off spot
MODEL_U_CAP = 0.5  # dF/dS blows up as T -> 0


def _check_key(asset: str, venue: str, req: RefRequest) -> None:
    """R1, B1: a model quote belongs to one strike and one target time. The key must be the one the
    Identity check builds with `feeds.keys.dated_key`: base `<ASSET>-USD`, strike text, target time."""
    text = req.key.strike_or_bucket
    try:
        ok = (
            text is not None and req.strike is not None
            and float(text) == float(strike_text(req.strike))
            and req.key.market == f"{asset}-USD{TARGET_SEP}{target_text(req.target_time)}"
        )
    except ValueError:
        ok = False
    if not ok:
        raise FeedError(f"{venue}: key {req.key.market!r}/{text!r} does not match the request")


class PriceModelFeed:
    venue: RefVenue

    def __init__(self, asset: Literal["HBAR", "SAUCE"], spot: SpotFeed, vol: EwmaVol) -> None:
        self.venue = "price_model:HBAR" if asset == "HBAR" else "price_model:SAUCE"
        self.asset = asset
        self.spot = spot
        self.vol = vol
        self._read: SpotRead | None = None

    def refresh(self) -> None:
        read = self.spot.read()
        if not math.isfinite(read.price_usd) or read.price_usd <= 0:
            raise FeedError(f"{self.venue}: spot price is not usable")
        with parsing(self.venue):
            self.vol.update(read.price_usd, read.venue_ts or read.read_at)
        self._read = read

    def markets(self) -> Sequence[RefMarket]:
        """One model market per asset, for the Identity check (ticket 9) to match as ADJUSTABLE.

        Its key has no strike. A quote request must use a key with the strike and target time (`feeds.keys.dated_key`).
        """
        return [RefMarket(
            venue=self.venue,
            key=RefKey(venue=self.venue, market=f"{self.asset}-USD", strike_or_bucket=None),
            title=f"{self.asset}/USD digital model",
            rules_text=(
                f"Model price from {_SOURCE_TEXT[self.asset]} and an EWMA volatility estimate. "
                "P(price at the target time is at or above the strike) = N(d2), zero drift."
            ),
            close_time=None,
            is_mirror=False,
        )]

    def _model_u(self, spot: float, strike: float, t_years: float, p: float) -> float:
        """R117: vol-band term (half the spread of F over sigma 60%-100%) plus the spot-lag term
        (F moved by a spot error of CHAINLINK_LAG_FRAC for HBAR, SAUCE_CLOSE_FRAC for SAUCE).
        No age term. Clipped to MODEL_U_CAP."""
        lo, hi = VOL_BAND
        band = abs(digital_prob(spot, strike, lo, t_years) - digital_prob(spot, strike, hi, t_years)) / 2.0
        frac = CHAINLINK_LAG_FRAC if self.asset == "HBAR" else SAUCE_CLOSE_FRAC
        sigma = self.vol.sigma
        lag = max(abs(digital_prob(spot * (1.0 + sign * frac), strike, sigma, t_years) - p) for sign in (-1, 1))
        return min(MODEL_U_CAP, band + lag)

    def quote(self, req: RefRequest) -> RefQuote:
        if req.key.venue != self.venue:
            raise FeedError(f"{self.venue}: request for {req.key.venue}")
        read = self._read
        if read is None:
            raise FeedError(f"{self.venue}: no spot read yet")
        if req.strike is None or req.strike <= 0:
            raise FeedError(f"{self.venue}: request has no strike")
        _check_key(self.asset, self.venue, req)
        with parsing(self.venue):
            t_years = (req.target_time - read.read_at).total_seconds() / YEAR_S
            sigma = self.vol.sigma
            p = digital_prob(read.price_usd, req.strike, sigma, t_years)
            if not (math.isfinite(sigma) and math.isfinite(p)):
                raise FeedError(f"{self.venue}: model output is not finite")
            return RefQuote(
                key=req.key, yes_prob=Prob(p), depth_usd=Usd(0.0),  # no book: depth 0 [I]
                read_at=read.read_at, venue_ts=read.venue_ts, ts_source=read.ts_source,
                model_u=Prob(self._model_u(read.price_usd, req.strike, t_years, p)),
            )
