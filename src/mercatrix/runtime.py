"""Runtime config (R110): where the process runs. Env vars only; not hashed. Lane 1."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, cast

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
    ens_name: str | None = None  # ENS_NAME (R136): optional; named in the `config` record; agent and kit only


_COMMON = ("POLICY_PATH", "STORE_PATH", "JSONL_PATH", "HEDERA_NETWORK", "MIRROR_BASE_URL")
_ROLE_REQUIRES: dict[Role, tuple[str, ...]] = {
    "agent": ("HEDERA_ACCOUNT_ID", "EVM_ADDRESS"),
    "kit": ("HEDERA_ACCOUNT_ID", "EVM_ADDRESS"),
    "web": ("CORS_ORIGIN",),  # web has no chain role: no account ids
}
_LIVE_REQUIRES: dict[Role, tuple[str, ...]] = {"agent": ("HCS_TOPIC_ID",), "kit": ("HCS_TOPIC_ID",), "web": ()}


def _env(name: str) -> str | None:
    return os.environ.get(name) or None  # empty counts as missing


def load_runtime(role: Role) -> RuntimeConfig:
    """Reads POLICY_PATH first, then the mode from that Policy file, then the role's vars.

    A missing required var raises ConfigMissing naming it (names only, never values).
    PAPER needs no HCS_TOPIC_ID (it is None in PAPER); web needs CORS_ORIGIN and no account ids.
    """
    from mercatrix.policy import load_policy
    from mercatrix.records import check_ens_name

    missing = [n for n in _COMMON + _ROLE_REQUIRES[role] if _env(n) is None]
    policy_path = _env("POLICY_PATH")
    if policy_path is None:
        raise ConfigMissing(f"missing env vars for {role}: {', '.join(missing)}")
    try:
        mode = load_policy(policy_path)[0].mode
    except FileNotFoundError:
        raise ConfigMissing(f"POLICY_PATH names no file (role {role})") from None
    if mode == "LIVE":
        missing += [n for n in _LIVE_REQUIRES[role] if _env(n) is None]
    network = _env("HEDERA_NETWORK")
    if network is not None and network not in ("mainnet", "testnet"):
        missing.append("HEDERA_NETWORK (must be mainnet or testnet)")
    if missing:
        raise ConfigMissing(f"missing env vars for {role} in {mode}: {', '.join(missing)}")
    chain_role = role != "web"
    return RuntimeConfig(
        role=role,
        mode=mode,
        policy_path=policy_path,
        store_path=cast(str, _env("STORE_PATH")),
        jsonl_path=cast(str, _env("JSONL_PATH")),
        hedera_network=cast(Literal["mainnet", "testnet"], network),
        account_id=_env("HEDERA_ACCOUNT_ID") if chain_role else None,
        evm_address=_env("EVM_ADDRESS") if chain_role else None,
        hcs_topic_id=_env("HCS_TOPIC_ID") if mode == "LIVE" else None,
        mirror_base_url=cast(str, _env("MIRROR_BASE_URL")),
        cors_origin=_env("CORS_ORIGIN") if role == "web" else None,
        ens_name=check_ens_name(ens) if chain_role and (ens := _env("ENS_NAME")) else None,
    )
