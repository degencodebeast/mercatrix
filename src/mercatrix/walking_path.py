"""R90 walking-path fixture: one Prism BTC market priced from one Deribit option.

Lane 1 owns this file. The stubs in venue, identity, feeds and pricer read it, so the first
merge gives one fair price with no live call. When a lane 2 ticket replaces its stub, it drops
its import of this module.

Sources:
- The Prism market (id, title, rules text, close time) is a recorded public GetMarkets row
  (mainnet, read 2026-12-04).
- The Deribit instrument and its terms are the public instrument record BTC-18DEC26-60000-C.
- WALKING_YES_PROB is NOT a market read. It is a fixed stub value [I]: the digital N(d2) with
  the recorded BTC index 48776.72 (2026-12-04), strike 60000, about 11.6 days to the Prism close,
  and an assumed sigma of 0.5. Ticket 7 replaces it with real Deribit reads.
"""

from __future__ import annotations

from datetime import UTC, datetime

from mercatrix.domain import (
    IdentityResult,
    MarketId,
    MatchClass,
    Micros,
    PrismMarket,
    Prob,
    RefKey,
    RefMarket,
    RefQuote,
    RefRequest,
    Usd,
)

WALKING_MARKET = MarketId("01a21f39-d771-70ef-944d-5abc2cf85d99")
WALKING_TITLE = "Will Bitcoin (BTC) be at or above $60,000 on December 16, 2026 at 18:00 UTC?"
WALKING_RULES = (
    "Use the Chainlink BTC/USD proxy on Ethereum mainnet at 0xF4030086522a5bEEa4988F8cA5B36dbC97BeE88c.\n\n"
    "Select the completed round with the greatest nonzero updatedAt at or before December 16, 2026 at "
    "18:00:00 UTC and a positive answer. Follow the proxy’s phase history. If timestamps tie, use the "
    "latest finalized round published by the cutoff. The selected round counts regardless of age.\n\n"
    "Convert the raw answer using the proxy’s decimals(). Resolve YES if the unrounded value is at "
    "least $60,000 USD, including equality. Resolve NO if it is lower."
)
WALKING_CLOSES_AT = datetime(2026, 12, 16, 18, 0, 0, tzinfo=UTC)
WALKING_TICK = Micros(10_000)  # 1c [I]

WALKING_REF_KEY = RefKey(venue="deribit", market="BTC-18DEC26-60000-C", strike_or_bucket="60000")
WALKING_REF_TEXT = (
    "European call option on BTC with strike 60,000 USD. Expiry: 18 December 2026 at 08:00 UTC. "
    "Delivery price: time-weighted average of the Deribit BTC index (btc_usd) as measured between "
    "07:30 and 08:00 UTC on the expiry date."
)
WALKING_REF_CLOSE = datetime(2026, 12, 18, 8, 0, 0, tzinfo=UTC)
WALKING_READ_AT = datetime(2026, 12, 4, 22, 0, 0, tzinfo=UTC)
WALKING_YES_PROB = Prob(0.011)
WALKING_DEPTH = Usd(1000.0)

WALKING_PRISM_MARKET = PrismMarket(
    market=WALKING_MARKET,
    title=WALKING_TITLE,
    rules_text=WALKING_RULES,
    closes_at=WALKING_CLOSES_AT,
    tick=WALKING_TICK,
)

WALKING_REF_MARKET = RefMarket(
    venue="deribit",
    key=WALKING_REF_KEY,
    title="Deribit BTC-18DEC26-60000-C (European call option)",
    rules_text=WALKING_REF_TEXT,
    close_time=WALKING_REF_CLOSE,
    is_mirror=False,
)

WALKING_IDENTITY = IdentityResult(
    market=WALKING_MARKET,
    ref=WALKING_REF_KEY,
    match=MatchClass.ADJUSTABLE,
    reasons=("observation single_reading vs average_window; data source chainlink vs deribit_index",),
    venue_read=None,
    ref_read=None,
    venue_hash=None,
    ref_hash=None,
)

WALKING_REQUEST = RefRequest(key=WALKING_REF_KEY, target_time=WALKING_CLOSES_AT, strike=60000.0)

WALKING_QUOTE = RefQuote(
    key=WALKING_REF_KEY,
    yes_prob=WALKING_YES_PROB,
    depth_usd=WALKING_DEPTH,
    read_at=WALKING_READ_AT,
    venue_ts=WALKING_READ_AT,
    ts_source="venue",
)
