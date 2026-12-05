"""Policy: the hard limits. Frozen; the agent cannot change it (R3, R4).

The Policy hash is sha256 over canonical JSON of the parsed TOML file. No network lookup and
no normalization before hashing (E6), so every process gets the same hash from the same file.
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, fields
from datetime import timedelta
from typing import Any, Literal

from mercatrix.domain import Prob, Usd

# Fields stored in the TOML as whole seconds and loaded as timedelta.
_DURATION_FIELDS = frozenset(
    {"take_per_market_every", "take_min_order_age", "hold_log_every", "review_cooldown", "metadata_refresh"}
)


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
    net_timeout_s: float = 8.0
    metadata_refresh: timedelta = timedelta(minutes=30)
    seed_accounts: tuple[str, ...] = ("0.0.10942344",)
    prism_contract_id: str = "0.0.10942279"
    usdc_token_id: str = "0.0.456858"
    hedge_min_usd: Usd = Usd(2.0)


def policy_hash(toml_text: str) -> str:
    """sha256 hex over canonical JSON (sorted keys, no spaces) of the parsed TOML."""
    parsed = tomllib.loads(toml_text)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _policy_from_parsed(parsed: dict[str, Any]) -> Policy:
    names = {f.name for f in fields(Policy)}
    unknown = sorted(set(parsed) - names)
    missing = sorted(names - set(parsed))
    if unknown or missing:
        raise ValueError(f"policy file fields: unknown {unknown}, missing {missing}")
    if parsed["mode"] not in ("LIVE", "PAPER"):
        raise ValueError("policy mode must be LIVE or PAPER")
    values: dict[str, Any] = {}
    for f in fields(Policy):
        v = parsed[f.name]
        if f.name in _DURATION_FIELDS:
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ValueError(f"{f.name} must be whole seconds")
            v = timedelta(seconds=v)
        elif f.name == "seed_accounts":
            if not isinstance(v, list) or not all(isinstance(a, str) for a in v):
                raise ValueError("seed_accounts must be a list of strings")
            v = tuple(v)
        values[f.name] = v
    return Policy(**values)


def load_policy(path: str) -> tuple[Policy, str]:
    """(Policy, policy hash) from one read of the file. No network, no normalization."""
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8")
    return _policy_from_parsed(tomllib.loads(text)), policy_hash(text)


def policy_file_writable(path: str) -> bool:
    """R3: True when this process may write the file; preflight (ticket 4b) FAILs on True."""
    return os.access(path, os.W_OK)
