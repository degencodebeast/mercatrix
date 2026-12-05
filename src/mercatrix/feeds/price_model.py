"""Price model feed (R117): digital P(S_T > K) = N(d2) from spot and EWMA sigma. Lane 2, ticket 7."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from mercatrix.domain import Prob, RefKey, RefMarket, RefQuote, RefRequest, RefVenue, Usd
from mercatrix.feeds._http import parsing
from mercatrix.feeds.hub import FeedError
from mercatrix.feeds.model import YEAR_S, EwmaVol, digital_prob
from mercatrix.feeds.spot import SpotFeed, SpotRead

_SOURCE_TEXT = {
    "HBAR": "the Chainlink HBAR/USD data feed on Hedera mainnet",
    "SAUCE": "the SaucerSwap SAUCE/USD price",
}


def strike_text(strike: float) -> str:
    """Canonical strike text for a price model RefKey: `format(strike, "g")`, e.g. 0.25 -> "0.25"."""
    return format(strike, "g")


def _check_key(venue: str, req: RefRequest) -> None:
    """R1: a model quote belongs to one strike. The key must carry the strike the request asks for."""
    text = req.key.strike_or_bucket
    try:
        ok = text is not None and req.strike is not None and float(text) == float(strike_text(req.strike))
    except ValueError:
        ok = False
    if not ok:
        raise FeedError(f"{venue}: key strike {text!r} does not match request strike {req.strike!r}")


class PriceModelFeed:
    venue: RefVenue

    def __init__(self, asset: Literal["HBAR", "SAUCE"], spot: SpotFeed, vol: EwmaVol | None = None) -> None:
        self.venue = "price_model:HBAR" if asset == "HBAR" else "price_model:SAUCE"
        self.asset = asset
        self.spot = spot
        self.vol = vol if vol is not None else EwmaVol()
        self._read: SpotRead | None = None

    def refresh(self) -> None:
        read = self.spot.read()
        with parsing(self.venue):
            self.vol.update(read.price_usd, read.venue_ts or read.read_at)
        self._read = read

    def markets(self) -> Sequence[RefMarket]:
        """One model market per asset, for the Identity check (ticket 9) to match as ADJUSTABLE.

        Its key has no strike. A quote request must use a key with the strike (see `strike_text`).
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

    def quote(self, req: RefRequest) -> RefQuote:
        if req.key.venue != self.venue:
            raise FeedError(f"{self.venue}: request for {req.key.venue}")
        read = self._read
        if read is None:
            raise FeedError(f"{self.venue}: no spot read yet")
        if req.strike is None or req.strike <= 0:
            raise FeedError(f"{self.venue}: request has no strike")
        _check_key(self.venue, req)
        with parsing(self.venue):
            t_years = (req.target_time - read.read_at).total_seconds() / YEAR_S
            p = digital_prob(read.price_usd, req.strike, self.vol.sigma, t_years)
            return RefQuote(
                key=req.key, yes_prob=Prob(p), depth_usd=Usd(0.0),  # no book: depth 0 [I]
                read_at=read.read_at, venue_ts=read.venue_ts, ts_source=read.ts_source,
            )
