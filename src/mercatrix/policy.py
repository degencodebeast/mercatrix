"""Policy: the hard limits. Frozen; the agent cannot change it (R3, R4).

The Policy hash is sha256 over canonical JSON of the parsed TOML file. No network lookup and
no normalization before hashing (E6), so every process gets the same hash from the same file.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tomllib
import typing
import uuid
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from mercatrix.domain import EVENT_NAME_MAX, Prob, Usd


EVENT_WINDOW_MAX_S = 48 * 3600  # spec 7.10 style bound [I]: a window is at most 48 h
EVENT_WIDEN_MAX = 0.10  # [I] cap on the half-spread an event may add (delta_min is 0.02)
_EVENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .:/+()-]*")
_EVENT_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")  # the full form only
_EVENT_KEYS = ("name", "at", "markets", "window_before_s", "window_after_s", "widen")


@dataclass(frozen=True)
class ScheduledEvent:
    """A known event time. From `at - before` to `at + after` (both ends inside) decide() adds `widen` to the
    half-spread of the listed markets. It can only widen (ticket 20)."""

    name: str
    at: datetime  # UTC
    markets: tuple[str, ...]  # Prism market ids (UUID form)
    before: timedelta
    after: timedelta
    widen: Prob


@dataclass(frozen=True)
class Policy:
    mode: Literal["LIVE", "PAPER"]
    delta_min: Prob = Prob(0.02)
    a_u: float = 1.0
    b_sigma: float = 1.0
    t_cancel_s: float = 60.0
    psi: float = 0.0
    tick_s: float = 10.0
    unit_usd: Usd = Usd(1.0)
    max_inventory_usd_per_market: Usd = Usd(1.0)
    capital_cap_usd: Usd = Usd(4.0)
    session_loss_stop_usd: Usd = Usd(2.0)
    daily_loss_stop_usd: Usd = Usd(3.0)
    reducing_at_session_loss_frac: float = 0.5
    max_gap_h: float = 72.0
    max_ref_spread: Prob = Prob(0.10)  # R87: a CLOB reference quote with ask - bid above this is unusable
    stale_reference_s: float = 120.0
    stale_resume_ticks: int = 3
    stale_pulls_per_hour_trip: int = 3
    reprice_min_ticks: int = 1
    reprice_toward_min: Prob = Prob(0.01)
    cancel_resend_after_s: float = 60.0
    cancel_resend_max: int = 3
    pending_lookup_after_s: float = 5.0
    take_edge_minus_u: Prob = Prob(0.20)
    take_per_market_every: timedelta = timedelta(hours=1)
    take_min_order_age: timedelta = timedelta(minutes=10)
    take_live: bool = False
    gone_after_missed_reads: int = 2
    cancel_all_timeout_s: float = 60.0
    hold_log_every: timedelta = timedelta(minutes=15)
    llm_cap_agent_usd: Usd = Usd(4.0)
    llm_cap_try_usd: Usd = Usd(1.0)
    veto_timeout_s: float = 20.0
    review_cooldown: timedelta = timedelta(minutes=10)
    breaker_trips_to_halt: int = 3
    balance_tolerance_usd: Usd = Usd(0.05)
    hbar_fee_budget: float = 5.0
    cash_check_every_s: float = 600.0  # R131: the periodic USDC balance check
    net_timeout_s: float = 8.0
    metadata_refresh: timedelta = timedelta(minutes=30)
    seed_accounts: tuple[str, ...] = ("0.0.10942344",)
    prism_contract_id: str = "0.0.10942279"
    usdc_token_id: str = "0.0.456858"
    hedge_min_usd: Usd = Usd(2.0)
    # R126: stale window per reference venue, seconds (a Price model quote uses its spot source's window)
    stale_deribit_s: float = 120.0
    stale_polymarket_s: float = 120.0
    stale_saucerswap_s: float = 360.0
    stale_chainlink_s: float = 1200.0
    # R54: EWMA volatility for the Price model [I: uncalibrated priors]
    ewma_sigma0: float = 0.7
    ewma_half_life_s: float = 3600.0
    ewma_floor: float = 0.05
    # R133: pricer constants [I: uncalibrated priors]. Rates are probability per sqrt(hour).
    sigma_f_floor: float = 0.02  # floor of sigma_F, the EWMA rate of F's own moves
    u_age_rate_min: float = 0.02  # lowest rate at which u grows with sqrt(age) (pricer.u_at_age)
    sigma_f_half_life_s: float = 3600.0  # EWMA half-life of F's moves
    adjustable_basis_u: Prob = Prob(0.01)  # u added by a listed ADJUSTABLE reference (basis)
    one_source_u: Prob = Prob(0.02)  # u added when F has one source (R87 src1)
    u_weight_floor: float = 0.005  # a quote's u for its weight never goes below this
    scheduled_events: tuple[ScheduledEvent, ...] = ()  # ticket 20: widen before known events (one-way)


@dataclass(frozen=True)
class Rule:
    """A numeric Policy field's allowed range (spec 7.10, R127). Every value must also be finite."""

    lo: float
    lo_incl: bool  # True: x >= lo; False: x > lo
    hi: float | None = None
    hi_incl: bool = True  # True: x <= hi; False: x < hi

    def text(self) -> str:
        low = f"{'>=' if self.lo_incl else '>'} {self.lo:g}"
        return low if self.hi is None else f"{low} and {'<=' if self.hi_incl else '<'} {self.hi:g}"

    def holds(self, x: float) -> bool:
        if not math.isfinite(x) or (x < self.lo if self.lo_incl else x <= self.lo):
            return False
        return self.hi is None or (x <= self.hi if self.hi_incl else x < self.hi)


_POS = Rule(0.0, False)  # finite, > 0
_COUNT = Rule(1.0, True)  # int, >= 1
_PROB = Rule(0.0, False, 1.0, False)  # 0 < x < 1
_WINDOW = Rule(0.0, False, 3600.0)  # R126: 0 < x <= 3600 s

# Spec 7.10: one written rule per numeric Policy field. A new numeric field needs its row here; the test
# test_policy_rejects_bad_numbers fails without it. Durations (timedelta) are checked in seconds.
POLICY_RULES: dict[str, Rule] = {
    "psi": Rule(0.0, True),  # 0 is the valid default (no inventory skew)
    "delta_min": Rule(0.0, False, 0.5, False),  # a probability half-spread
    "reprice_toward_min": _PROB,
    "take_edge_minus_u": _PROB,
    "reducing_at_session_loss_frac": Rule(0.0, False, 1.0, True),
    "stale_deribit_s": _WINDOW,
    "stale_polymarket_s": _WINDOW,
    "stale_saucerswap_s": _WINDOW,
    "stale_chainlink_s": Rule(0.0, False, 1200.0),  # R126 N1 cap
    "a_u": _POS,
    "b_sigma": _POS,
    "t_cancel_s": _POS,
    "tick_s": _POS,
    "unit_usd": _POS,
    "max_inventory_usd_per_market": _POS,
    "capital_cap_usd": _POS,
    "session_loss_stop_usd": _POS,
    "daily_loss_stop_usd": _POS,
    "max_gap_h": _POS,
    "max_ref_spread": _PROB,
    "stale_reference_s": _POS,
    "ewma_sigma0": Rule(0.0, False, 10.0),  # 0 < x <= 10 [I] (controller, spec 7.10)
    "ewma_half_life_s": _POS,
    "ewma_floor": _POS,  # and <= ewma_sigma0 (checked across fields)
    "cancel_resend_after_s": _POS,
    "pending_lookup_after_s": _POS,
    "cancel_all_timeout_s": _POS,
    "llm_cap_agent_usd": _POS,
    "llm_cap_try_usd": _POS,
    "veto_timeout_s": _POS,
    "balance_tolerance_usd": _POS,
    "hbar_fee_budget": _POS,
    "cash_check_every_s": Rule(60.0, True, 3600.0, True),  # R131
    "net_timeout_s": _POS,
    "hedge_min_usd": _POS,
    # R133 pricer fields (spec 7.10; gate-09 M3: a weight floor near 1e-150 underflows or overflows) [I bounds]
    "sigma_f_floor": Rule(1e-6, True, 1.0, False),
    "u_age_rate_min": Rule(0.0, True, 1.0, False),  # 0: no age term (a written choice)
    "sigma_f_half_life_s": Rule(1.0, True, 86400.0, True),
    "adjustable_basis_u": Rule(0.0, True, 0.5, False),  # 0: no basis add-on
    "one_source_u": Rule(0.0, True, 0.5, False),
    "u_weight_floor": Rule(1e-6, True, 0.5, True),
    "stale_resume_ticks": _COUNT,
    "stale_pulls_per_hour_trip": _COUNT,
    "reprice_min_ticks": _COUNT,
    "cancel_resend_max": _COUNT,
    "gone_after_missed_reads": _COUNT,
    "breaker_trips_to_halt": _COUNT,
    "take_per_market_every": _POS,
    "take_min_order_age": _POS,
    "hold_log_every": _POS,
    "review_cooldown": _POS,
    "metadata_refresh": _POS,
}


def _event_error(i: int, why: str) -> ValueError:
    return ValueError(f"policy field scheduled_events[{i}] {why}")


def _event_seconds(i: int, key: str, v: Any) -> timedelta:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= EVENT_WINDOW_MAX_S:
        raise _event_error(i, f"{key} must be a whole number of seconds from 0 to {EVENT_WINDOW_MAX_S}")
    return timedelta(seconds=v)


def _check_event(i: int, raw: Any) -> ScheduledEvent:
    if not isinstance(raw, dict) or set(raw) != set(_EVENT_KEYS):
        raise _event_error(i, f"must be a table with exactly the keys {', '.join(_EVENT_KEYS)}")
    name = raw["name"]
    if not isinstance(name, str) or len(name) > EVENT_NAME_MAX or not _EVENT_NAME.fullmatch(name):
        raise _event_error(i, f"name must be 1 to {EVENT_NAME_MAX} ASCII letters, digits, spaces or . : / + ( ) -")
    at_text = raw["at"]
    if not isinstance(at_text, str) or not _EVENT_AT.fullmatch(at_text):
        raise _event_error(i, "at must be a UTC time text like 2026-12-09T19:00:00Z")
    try:
        naive = datetime.fromisoformat(at_text[:-1])
    except ValueError:
        naive = None
    if naive is None or naive.tzinfo is not None:
        raise _event_error(i, "at must be a UTC time text like 2026-12-09T19:00:00Z")
    at = naive.replace(tzinfo=UTC)
    markets = raw["markets"]
    if not isinstance(markets, list) or not markets or len(set(markets)) != len(markets):
        raise _event_error(i, "markets must be a non-empty list of distinct market ids")
    for m in markets:
        try:
            ok = isinstance(m, str) and str(uuid.UUID(m)) == m
        except ValueError:
            ok = False
        if not ok:
            raise _event_error(i, "markets must hold Prism market ids (lower-case UUID form)")
    widen = raw["widen"]
    if isinstance(widen, bool) or not isinstance(widen, int | float) or not 0.0 < widen <= EVENT_WIDEN_MAX:
        raise _event_error(i, f"widen must be a number above 0 and at most {EVENT_WIDEN_MAX:g}")
    return ScheduledEvent(name, at, tuple(markets), _event_seconds(i, "window_before_s", raw["window_before_s"]),
                          _event_seconds(i, "window_after_s", raw["window_after_s"]), Prob(float(widen)))


def _check_events(v: Any) -> tuple[ScheduledEvent, ...]:
    if not isinstance(v, list):
        raise ValueError("policy field scheduled_events must be a list of tables")
    return tuple(_check_event(i, raw) for i, raw in enumerate(v))


def numeric_policy_fields() -> set[str]:
    """Policy fields typed int, float (incl. Prob, Usd) or timedelta."""
    hints = typing.get_type_hints(Policy)
    return {f.name for f in fields(Policy) if _base_type(hints[f.name]) in (int, float, timedelta)}


def policy_hash(toml_text: str) -> str:
    """sha256 hex over canonical JSON (sorted keys, no spaces) of the parsed TOML."""
    parsed = tomllib.loads(toml_text)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _base_type(t: Any) -> Any:
    """Prob and Usd are NewTypes of float: check them as float."""
    while hasattr(t, "__supertype__"):
        t = t.__supertype__
    return t


def _check_field(name: str, annotation: Any, v: Any) -> Any:
    """Check one TOML value against its Policy annotation. bool must be bool; int must be int
    (not bool); float takes int or float (not bool); durations are whole seconds. Every number then
    meets its POLICY_RULES row (R127, spec 7.10): finite and in range."""
    t = _base_type(annotation)
    if name == "mode":
        if v not in ("LIVE", "PAPER"):
            raise ValueError("policy field mode must be LIVE or PAPER")
        return v
    if t is bool:
        if not isinstance(v, bool):
            raise ValueError(f"policy field {name} must be true or false")
        return v
    if t is str:
        if not isinstance(v, str) or not v:
            raise ValueError(f"policy field {name} must be a non-empty string")
        return v
    if name == "scheduled_events":
        return _check_events(v)
    if name == "seed_accounts":
        if not isinstance(v, list) or not all(isinstance(a, str) and a for a in v):
            raise ValueError("policy field seed_accounts must be a list of strings")
        return tuple(v)
    if isinstance(v, bool):
        raise ValueError(f"policy field {name} must be a number, not true/false")
    if t in (timedelta, int) and not isinstance(v, int):
        raise ValueError(f"policy field {name} must be a whole number" + (" of seconds" if t is timedelta else ""))
    if t is float and not isinstance(v, int | float):
        raise ValueError(f"policy field {name} must be a number")
    if t not in (timedelta, int, float):
        raise ValueError(f"policy field {name} has an unchecked type")
    rule = POLICY_RULES.get(name)
    if rule is None:
        raise ValueError(f"policy field {name} has no rule (spec 7.10)")
    if not rule.holds(float(v)):
        raise ValueError(f"policy field {name} must be finite and {rule.text()}")
    if t is timedelta:
        return timedelta(seconds=v)
    return float(v) if t is float else v


def _policy_from_parsed(parsed: dict[str, Any]) -> Policy:
    names = {f.name for f in fields(Policy)}
    unknown = sorted(set(parsed) - names)
    missing = sorted(names - set(parsed))
    if unknown or missing:
        raise ValueError(f"policy file fields: unknown {unknown}, missing {missing}")
    hints = typing.get_type_hints(Policy)
    values: dict[str, Any] = {f.name: _check_field(f.name, hints[f.name], parsed[f.name]) for f in fields(Policy)}
    if values["ewma_floor"] > values["ewma_sigma0"]:
        raise ValueError("policy field ewma_floor must be <= ewma_sigma0")
    return Policy(**values)


def load_policy(path: str) -> tuple[Policy, str]:
    """(Policy, policy hash) from one read of the file. No network, no normalization."""
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8")
    return _policy_from_parsed(tomllib.loads(text)), policy_hash(text)


def policy_file_writable(path: str) -> bool:
    """R3: True when this process may write the file; preflight (ticket 4b) FAILs on True."""
    return os.access(path, os.W_OK)
