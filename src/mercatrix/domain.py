"""Shared value types and ports. No I/O. Every module may import this.

Lane 1 owns this file. A change after ticket 1a needs its own small lane 1 ticket.
Types that cross a module boundary live here, so a lane 2 ticket cannot change a
contract by editing its own module.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, NewType, Protocol

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.pricer import PriceBook

MarketId = NewType("MarketId", str)  # Prism market id
IntentId = NewType("IntentId", str)  # Prism prediction intent (order) id
TxId = NewType("TxId", str)  # Hedera transaction id, e.g. 0.0.123@1733400000.000000001
TextHash = NewType("TextHash", str)  # sha256 of normalized rule text (LLM cache key)
Micros = NewType("Micros", int)  # Prism wire price unit: 1_000_000 = 1.00; 10_000 = 1c
Usd = NewType("Usd", float)  # money (caps, cash, loss); compare only through usd_micros() (R129)
Shares = NewType("Shares", int)  # R129: integer MICRO-shares (venue unit): 1_000_000 = one share
Prob = NewType("Prob", float)  # 0..1, YES probability (F, u, delta live here; orders use Micros)

MICROS_PER_UNIT = 1_000_000

# R134(a): the Hold code of a market whose legal sides wait out the resume count after an R134 cancel. Shared by
# strategy (writes it) and risk (counts it); the gate reads this code, never the why text (gate ruling, 4a).
RESUME_WAIT = "resume_wait"

Side = Literal["BUY_YES", "BUY_NO"]  # Prism short YES = BUY_NO


def prob_to_micros(p: Prob) -> Micros:
    """R2: the one Prob -> Micros conversion (nearest whole Micro)."""
    if not 0.0 <= p <= 1.0:
        raise ValueError("probability outside [0, 1]")
    return Micros(round(p * MICROS_PER_UNIT))


def usd_micros(x: Usd) -> int:
    """R129: the one way to compare or add money. Usd is float USD; every check (cap, loss, size) rounds it to
    integer micro-USD here first, so no check needs a tolerance."""
    return round(x * MICROS_PER_UNIT)


def paid_micros(side: Side, yes_price: Micros) -> int:
    """Micro-USD paid per share: the yes price for BUY_YES, 1 - yes price for BUY_NO (our ask)."""
    if not 0 < yes_price < MICROS_PER_UNIT:
        raise ValueError("yes price outside (0, 1_000_000)")
    return yes_price if side == "BUY_YES" else MICROS_PER_UNIT - yes_price


def yes_price_of(side: Side, price: Micros) -> Micros:
    """An order's YES price. Order prices are the price paid for the side bought: BUY_NO at p is YES at 1 - p."""
    return price if side == "BUY_YES" else Micros(MICROS_PER_UNIT - price)


def to_micro_shares(usd: Usd, side: Side, yes_price: Micros) -> Shares:
    """R129: the one USD -> Shares conversion, at send. Integer and floored, so exposure <= the USD size:
    QTY = COLLATERAL * 1_000_000 // PRICE with PRICE the micro-USD paid per share. Raises ValueError for a size
    below one micro-USD or a yes price outside (0, 1)."""
    u = usd_micros(usd)
    if u <= 0:
        raise ValueError("order size must be at least one micro-USD")
    return Shares(u * MICROS_PER_UNIT // paid_micros(side, yes_price))


def exposure_usd(shares: Shares, side: Side, yes_price: Micros) -> Usd:
    """R129: the one Shares -> USD cost: BUY_YES shares x yes price; BUY_NO shares x (1 - yes price)."""
    return Usd(shares * paid_micros(side, yes_price) / MICROS_PER_UNIT / MICROS_PER_UNIT)


def micros_to_prob(m: Micros) -> Prob:
    """R2: Micros -> Prob for display and records."""
    if not isinstance(m, int) or isinstance(m, bool):
        raise TypeError("Micros must be an int")
    if not 0 <= m <= MICROS_PER_UNIT:
        raise ValueError("Micros outside [0, 1_000_000]")
    return Prob(m / MICROS_PER_UNIT)


class MatchClass(enum.StrEnum):
    SAME = "SAME"
    ADJUSTABLE = "ADJUSTABLE"
    DIFFERENT = "DIFFERENT"
    NO_REFERENCE = "NO_REFERENCE"  # use the Price model (HBAR, SAUCE): always priced as ADJUSTABLE


class DecisionKind(enum.StrEnum):  # GLOSSARY "Decision": market Decisions only
    QUOTE = "quote"
    REPRICE = "reprice"
    HOLD = "hold"
    REFUSE = "refuse"
    PULL = "pull"
    TAKE = "take"


RecordKind = Literal[
    "quote", "reprice", "hold", "refuse", "pull", "take",  # market Decisions
    "state", "config", "identity",  # account records, not Decisions
]


@dataclass(frozen=True)
class PrismKey:
    """R1: full identity of a Prism price series."""

    market: MarketId
    outcome: Literal["YES", "NO"]


RefVenue = Literal["polymarket", "kalshi", "deribit", "price_model:HBAR", "price_model:SAUCE"]
REF_VENUES: frozenset[str] = frozenset(
    {"polymarket", "kalshi", "deribit", "price_model:HBAR", "price_model:SAUCE"}
)


@dataclass(frozen=True)
class RefKey:
    """R1: full identity of a reference series."""

    venue: RefVenue
    market: str
    strike_or_bucket: str | None  # None only when the market has one strike

    def __post_init__(self) -> None:
        if self.venue not in REF_VENUES:
            raise ValueError("unknown reference venue")


SeriesKey = PrismKey | RefKey  # never a bare str; a mixed-key lookup must fail


class OrderState(enum.StrEnum):
    PENDING_CREATE = "PENDING_CREATE"
    UNKNOWN_SUBMIT = "UNKNOWN_SUBMIT"  # submit result unknown: never retry blind
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    PENDING_CANCEL = "PENDING_CANCEL"  # cancel ack is NOT final: live until N book reads miss it
    CANCELED = "CANCELED"
    FILLED = "FILLED"
    FAILED = "FAILED"


class TradingState(enum.StrEnum):
    ACTIVE = "ACTIVE"
    REDUCING = "REDUCING"
    HALTED = "HALTED"


CauseTag = Literal[
    "operator_stop", "stop_endpoint", "session_loss", "daily_loss", "stale_reference",
    "reconcile_mismatch", "inventory_limit", "breaker_escalation", "preflight_fail",
    "balance_mismatch", "unknown_submit", "shutdown", "rearm", "store_missing", "take_rested",
    "leave_orders", "resting_after_cancel_all", "cancel_not_working", "hcs_config_failed",
    "orders_left_at_exit",  # Q-04a-3 B: the restart after a shutdown that left own orders resting
    "startup_read_failed",
    "region_blocked",  # Prism refused 3 places in a row as not available in this region (grpc-status 7)
    "venue_refused",  # Prism answered HTTP 403 or 429: nothing more is sent until the operator restarts
]

LIVE_STATES = frozenset(
    {
        OrderState.PENDING_CREATE,
        OrderState.UNKNOWN_SUBMIT,
        OrderState.OPEN,
        OrderState.PARTIAL,
        OrderState.PENDING_CANCEL,
    }
)


@dataclass(frozen=True)
class QuotePair:
    """D1: either side may be None. Never both None (that is a Hold). Never bid >= ask."""

    bid: Micros | None  # BUY_YES price
    ask: Micros | None  # sell YES = BUY_NO at (1 - ask)
    size: Usd

    def __post_init__(self) -> None:
        if self.bid is None and self.ask is None:
            raise ValueError("QuotePair needs at least one side")
        if self.bid is not None and self.ask is not None and self.bid >= self.ask:
            raise ValueError("QuotePair bid must be below ask")


@dataclass(frozen=True)
class StalenessProof:
    first_seen: datetime
    age_source: Literal["uuid7", "first_seen"]
    age: timedelta
    fair_at_first_seen: Prob | None  # None when the order is older than our history (E5)
    fair_now: Prob
    order_price: Micros
    result: Literal["proven", "not_proven", "unknown_seen_before_start"]
    size_x_gap_usd: Usd


@dataclass(frozen=True)
class TakeOrder:
    target: IntentId
    side: Side
    price: Micros
    size: Usd
    staleness: StalenessProof


EVENT_NAME_MAX = 24  # bytes: a scheduled event name goes into the record (`ev`), which stays under 1024 bytes (R6)


@dataclass(frozen=True)
class Decision:
    """One choice about one market. Output of decide(); input to RiskGate, review, Executor, log."""

    market: MarketId
    kind: DecisionKind
    code: str  # stable reason code; Hold "change" compares code, not reason
    reason: str  # short code-made text with numbers
    clause: str | None
    match: MatchClass | None
    fair: Prob | None
    u: Prob | None
    delta: Prob | None
    quote: QuotePair | None
    take: TakeOrder | None
    reprice_id: IntentId | None = None
    reprice_phase: Literal["cancel", "place"] | None = None
    event: str | None = None  # ticket 20: the scheduled event whose window widened this Decision's quote


@dataclass(frozen=True)
class ReviewResult:
    verdict: Literal["proceed", "hold"]
    code: str
    cost_usd: Usd


# --- venue shapes ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BookOrder:
    intent: IntentId
    owner: str  # 0.0.x form
    side: Side
    price: Micros  # paid for the side bought (BUY_NO: the NO price)
    size: Shares
    filled: Shares
    remaining: Shares
    placed_at: datetime | None


@dataclass(frozen=True)
class Book:
    market: MarketId
    orders: tuple[BookOrder, ...]
    read_at: datetime


@dataclass(frozen=True)
class PrismMarket:
    market: MarketId
    title: str
    rules_text: str
    closes_at: datetime
    tick: Micros


@dataclass(frozen=True)
class Portfolio:
    open_intents: tuple[BookOrder, ...]
    positions: dict[PrismKey, Shares]  # yes and no positions, micro-shares (R128, R129)
    read_ok: bool


@dataclass(frozen=True)
class TxResult:
    tx: TxId
    status: Literal["SUCCESS", "FAILED", "UNKNOWN"]


@dataclass(frozen=True)
class SubmitResult:
    intent: IntentId | None
    tx: TxId | None
    status: Literal["ACCEPTED", "REJECTED", "UNKNOWN"]
    reason: str | None = None  # why the venue reply was not ACCEPTED: status codes and text only, never secrets


# --- feeds and identity shapes --------------------------------------------------------------


@dataclass(frozen=True)
class RefMarket:
    venue: RefVenue
    key: RefKey
    title: str
    rules_text: str
    close_time: datetime | None
    is_mirror: bool


@dataclass(frozen=True)
class RefQuote:
    key: RefKey
    yes_prob: Prob
    depth_usd: Usd
    read_at: datetime  # local time of our read
    venue_ts: datetime | None
    ts_source: Literal["venue", "local"]
    model_u: Prob | None = None  # Price model quotes: the model's own u term (R117, R96); None for markets


@dataclass(frozen=True)
class RefRequest:
    key: RefKey
    target_time: datetime
    strike: float | None


Underlying = Literal[
    "BTC", "HBAR", "SAUCE", "DOVU", "US_FED_FUNDS_TARGET", "US_UNEMPLOYMENT_U3",
    "SAUCERSWAP_VOLUME", "SAUCERSWAP_TVL", "OTHER",
]


class RuleRead(BaseModel):
    """Fields exactly as the P3 rule-reading prototype. Checked fields are Literal."""

    model_config = {"frozen": True, "extra": "forbid"}  # an extra key from the model is a schema error

    underlying: Underlying
    observation: Literal[
        "single_reading", "average_window", "any_time_in_period", "decision_outcome",
        "official_release", "other",
    ]
    comparison: Literal["ge", "gt", "le", "lt", "change_any", "no_change", "other"]
    threshold: float | None
    value_precision: Literal["continuous", "one_decimal", "not_applicable"]
    data_source: Literal[
        "chainlink", "cf_benchmarks_brti", "binance", "deribit_index", "saucerswap",
        "fomc_statement", "bls", "other",
    ]
    quote_currency: Literal["USD", "USDT", "none"]
    observation_time_utc: str | None
    reference_period: str | None
    rate_measure: Literal["either_endpoint", "upper_bound", "target_range", "not_applicable"]
    missing_data_rule: Literal["wait_for_data", "resolves_no_change", "none_stated"]
    payoff: Literal["binary", "vanilla_option"]
    evidence_quotes: list[str] = Field(default_factory=list)
    text_has_instructions_or_conflict: bool


@dataclass(frozen=True)
class ReadResult:
    text_hash: TextHash
    read: RuleRead | None
    problems: tuple[str, ...]
    cost_usd: Usd
    stop_reason: str


@dataclass(frozen=True)
class IdentityResult:
    market: MarketId
    ref: RefKey | None
    match: MatchClass
    reasons: tuple[str, ...]
    venue_read: RuleRead | None
    ref_read: RuleRead | None
    venue_hash: TextHash | None
    ref_hash: TextHash | None


@dataclass(frozen=True)
class FairPrice:
    market: MarketId
    fair: Prob
    u: Prob
    sigma_f: float
    sources: tuple[RefKey, ...]
    at: datetime


# --- ledger shapes --------------------------------------------------------------------------


@dataclass(frozen=True)
class OwnOrder:
    intent: IntentId
    tx: TxId | None
    market: MarketId
    side: Side
    price: Micros  # paid for the side bought (BUY_NO: the NO price)
    size: Shares
    filled: Shares
    state: OrderState
    missed_reads: int
    created_at: datetime
    ack_at: datetime | None
    cancel_sent_at: datetime | None
    gone_at: datetime | None
    fair_at_quote: Prob
    reprice_tag: IntentId | None
    cancel_sends: int


RepriceState = Literal["none", "cancel_pending", "ready"]


@dataclass(frozen=True)
class LedgerView:
    orders: tuple[OwnOrder, ...]
    inventory: dict[MarketId, Usd]  # signed YES-equivalent USD (cost of the net position) per market
    repricing: dict[MarketId, tuple[RepriceState, IntentId]]

    def exposure(self, market: MarketId | None = None) -> Usd:
        """|position| + the USD cost of live resting shares (LIVE_STATES incl. UNKNOWN_SUBMIT), R129."""
        markets = {market} if market is not None else set(self.inventory) | {o.market for o in self.orders}
        total = 0
        for m in markets:
            total += abs(usd_micros(self.inventory.get(m, Usd(0.0))))
            total += sum(
                usd_micros(exposure_usd(Shares(o.size - o.filled), o.side, yes_price_of(o.side, o.price)))
                for o in self.orders
                if o.market == m and o.state in LIVE_STATES
            )
        return Usd(total / MICROS_PER_UNIT)

    def cancel_pending(self, market: MarketId) -> bool:
        return any(o.market == market and o.state == OrderState.PENDING_CANCEL for o in self.orders)


@dataclass(frozen=True)
class FillEvent:
    fill_id: str
    intent: IntentId
    market: MarketId
    side: Side
    shares: Shares
    price: Micros
    fee_usd: Usd


# --- strategy, risk shapes ------------------------------------------------------------------


@dataclass(frozen=True)
class MarketView:
    """Everything decide() may look at for one market, frozen at tick start."""

    market: PrismMarket
    identity: tuple[IdentityResult, ...]
    fair: FairPrice | None
    repricing: RepriceState
    reprice_id: IntentId | None
    own: tuple[OwnOrder, ...]
    inventory: Usd
    foreign: tuple[tuple[BookOrder, datetime], ...]
    seed_accounts: frozenset[str]
    fair_history: PriceBook | None
    now: datetime
    # R134(a), Q-09-6 A: quotable ticks in a row per side since the last R134 cancel (a missing side = no recent
    # cancel). Owner: the RiskGate (as the R31 resume rule); agent._market_view fills it.
    side_resume: dict[Side, int] = field(default_factory=dict)


@dataclass(frozen=True)
class GateVerdict:
    approved: tuple[Decision, ...]
    fired: tuple[str, ...]


@dataclass(frozen=True)
class StateChange:
    old: TradingState
    new: TradingState
    cause: CauseTag
    who: Literal["gate", "operator-cli", "stop-endpoint"]
    detail: str
    at: datetime


@dataclass(frozen=True)
class LossView:
    session_usd: Usd
    daily_usd: Usd
    rebuilt_at: datetime


@dataclass(frozen=True)
class CashLedger:
    baseline_usdc: Usd
    adjustments_usdc: Usd
    expected_usdc: Usd


@dataclass(frozen=True)
class PreflightCheck:
    name: str
    result: Literal["PASS", "FAIL"]
    detail: str


@dataclass(frozen=True)
class PreflightReport:
    checks: tuple[PreflightCheck, ...]
    ok: bool


# --- status and web shapes ------------------------------------------------------------------


@dataclass(frozen=True)
class MarketStatus:
    market: MarketId
    title: str
    last_kind: DecisionKind | None
    last_code: str | None
    fair: Prob | None
    u: Prob | None
    our_bid: Micros | None
    our_ask: Micros | None
    best_bid: Micros | None
    best_ask: Micros | None
    foreign: tuple[tuple[Micros, Usd, bool], ...]
    pulled: bool


@dataclass(frozen=True)
class Status:
    run_id: str
    ri: str  # R112 (Q-01b-2): only from records.run_ref(run_id); the dashboard joins on it, never derives it
    uaid: str
    at: datetime
    markets: tuple[MarketStatus, ...]
    policy_hash: str
    mode: Literal["LIVE", "PAPER"]
    trading_state: TradingState
    cause: CauseTag | None
    breaker_trips: int
    capital_used_usd: Usd
    capital_cap_usd: Usd
    open_orders: int
    last_hcs_sequence: int | None
    llm_spent_usd: Usd
    config_seq: int | None = None  # Q-12-F2 A: HCS sequence of this run's `config` record (None: not logged)
    identity_seq: int | None = None  # and of its `identity` record
    source_ages_s: dict[str, float] = field(default_factory=dict)  # seconds since the last good read, per price source (venue)
    loss_today_usd: Usd | None = None  # the daily loss the last tick folded (R96); None before the first tick
    # Ticket 26 (display only, from reads the tick already made; {} when there is nothing to show):
    books: dict[str, dict[str, Any]] = field(default_factory=dict)  # per market: top 10 "bids"/"asks" [yes cents, usd] and "read_at"
    ref_prices: dict[str, dict[str, Any]] = field(default_factory=dict)  # per venue: newest quote "yes_prob", "market", "read_at"
    # Ticket 32 (display only; {} when there is nothing to show): per market, what we hold in USD. The same R129 basis as
    # capital_used_usd: |position| + the USD cost of live resting shares (LedgerView.exposure(market)).
    holding_usd: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class RuleDiff:
    venue_text: str
    ref_text: str | None
    clause: str | None
    match: MatchClass
    ref_venue: str | None = None
    ref_title: str | None = None
    venue_read: dict[str, Any] | None = None  # the stored RuleRead of each text (`rule_read` events); None when none was stored
    ref_read: dict[str, Any] | None = None
    venue_hash8: str | None = None  # first 8 hex of each text hash: the form of the record's `rh`
    ref_hash8: str | None = None


@dataclass(frozen=True)
class TryAnswer:
    match: MatchClass
    reasons: tuple[str, ...]
    fair: Prob | None
    u: Prob | None
    would: DecisionKind
    cached: bool
    label: Literal["LIVE", "PAPER", "TEST INPUT"]
    diff: RuleDiff | None


PlantedId = Literal["dip_to_60k", "planted_1", "planted_2"]


# --- ports ----------------------------------------------------------------------------------


class RuleReader(Protocol):
    """LLM port 1. Adapter: module `llm`. Any non-end_turn stop, refusal or schema error ->
    (None, cost, stop_reason)."""

    def read(self, title: str, text: str, venue_metadata: dict[str, str]) -> tuple[RuleRead | None, Usd, str]: ...


class VetoReviewer(Protocol):
    """LLM port 2. Fail closed: timeout, schema fail, refusal, spend cap -> verdict "hold"."""

    def review(self, d: Decision, gate_context: dict[str, object]) -> ReviewResult: ...


class Strategy(Protocol):
    def decide(self, v: MarketView, p: Policy) -> list[Decision]: ...
