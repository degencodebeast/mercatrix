"""Runtime config (R110): where the process runs. Env vars only; not hashed. Lane 1."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Role = Literal["agent", "web", "kit"]
Mode = Literal["LIVE", "PAPER"]


class ConfigMissing(Exception):
    """Names the missing env vars only. Raised before any network call."""


@dataclass(frozen=True)
class RuntimeConfig:
    role: Role
    mode: Mode  # read from the Policy file at POLICY_PATH, not passed in
    policy_path: str  # POLICY_PATH
    store_path: str  # STORE_PATH
    jsonl_path: str  # JSONL_PATH (PAPER records)
    hedera_network: Literal["mainnet", "testnet"]  # HEDERA_NETWORK
    account_id: str | None  # HEDERA_ACCOUNT_ID; agent and kit only
    evm_address: str | None  # EVM_ADDRESS; agent and kit only
    hcs_topic_id: str | None  # HCS_TOPIC_ID; required in LIVE, None in PAPER
    mirror_base_url: str  # MIRROR_BASE_URL
    cors_origin: str | None  # CORS_ORIGIN; web only


def load_runtime(role: Role) -> RuntimeConfig:
    """Reads POLICY_PATH first, then the mode from that Policy file. Real in 01a step 2."""
    raise NotImplementedError("load_runtime: ticket 01a step 2")
