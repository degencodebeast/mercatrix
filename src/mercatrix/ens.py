"""ENS agent identity (R136, ticket 18): ENSIP-26 text records, ENSIP-28 owned-account data records, calldata
for the builder to send, and the three "Verify this agent" checks. Pure and offline: nothing here calls a
network or holds a key. A reader (`EnsReader`) is the only door to a chain; tests use a fake.

Our own two-way link (labelled so in the README): the ENS `agent-context` names the UAID, the HCS topic and the
Policy hash; the HCS `config` record names the ENS name. ENSIP-25 needs an EVM registry contract and is not used.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from eth_abi.exceptions import DecodingError
from hiero_sdk_python.utils.crypto_utils import keccak256  # type: ignore[import-untyped]

from mercatrix.venue import ens_sig

__all__ = ["AgentFacts", "Check", "EnsReader", "dns_encode", "owned_account_records", "set_data_calldata", "set_text_calldata",
           "text_records", "verify_agent"]

ACCOUNT_CHAIN_ID = ens_sig.HEDERA_CHAIN_ID
MAX_EXPIRY_S = 2 * 365 * 86_400  # ENSIP-28: at most two years ahead


@dataclass(frozen=True)
class AgentFacts:
    """Everything the records say, taken from the running config. No default: nothing is hard-coded here."""

    name: str
    uaid: str
    topic_id: str
    policy_hash: str
    config_ref: str  # where the `config` record sits, for example `<topic>#<sequence>`
    dashboard_url: str
    description: str


class EnsReader(Protocol):
    """Reads the name's records (LIVE: the Universal Resolver on Sepolia; tests: a fake). None when unset."""

    def text(self, name: str, key: str) -> str | None: ...
    def data(self, name: str, key: str) -> bytes | None: ...


@dataclass(frozen=True)
class Check:
    name: str  # "policy_hash", "uaid" or "consent"
    ok: bool
    detail: str


def text_records(f: AgentFacts) -> dict[str, str]:
    """ENSIP-26: `agent-context` (JSON) and `agent-endpoint[web]`, plus the ENSIP-5 `description`."""
    if not f.dashboard_url.startswith(("https://", "http://")):
        raise ValueError("agent-endpoint[web] must be an http(s) URL")
    context = {"description": f.description, "uaid": f.uaid, "hcs_topic": f.topic_id, "policy_hash": f.policy_hash,
               "config_ref": f.config_ref, "dashboard": f.dashboard_url}
    return {"agent-context": json.dumps(context, sort_keys=True, separators=(",", ":")),
            "agent-endpoint[web]": f.dashboard_url, "description": f.description}


def owned_account_records(account: str, account_chain_id: int, expires_at: int, signature: bytes) -> dict[str, bytes]:
    """ENSIP-28 data records: the account list and the proof (`abi.encode(expiresAt, signature)`)."""
    a = account.lower().removeprefix("0x")
    return {
        f"accounts[{account_chain_id}]": abi_encode(["address"], ["0x" + a]),
        f"accounts[{account_chain_id}][0x{a}]": abi_encode(["uint256", "bytes"], [expires_at, signature]),
    }


def set_text_calldata(node: bytes, key: str, value: str) -> bytes:
    """`setText(bytes32,string,string)` calldata (ENSIP-5). The builder signs and sends it."""
    return keccak256(b"setText(bytes32,string,string)")[:4] + abi_encode(["bytes32", "string", "string"], [node, key, value])


def dns_encode(name: str) -> bytes:
    """The DNS wire form of an ENS name: each label as a length byte and its bytes, then a zero byte. `mercatrix.eth` is
    0x096d65726361747269780365746800. The ENSv2 resolver's `setData` reads its first argument in this form [E builder's
    Sepolia send: the 32-byte namehash reverts with DNSDecodingFailed]."""
    labels = name.split(".")
    if any(len(x.encode()) > 63 or len(x.encode()) == 0 for x in labels):
        raise ValueError("an ENS name needs 1 or more labels of 1 to 63 bytes")
    return b"".join(bytes([len(x.encode())]) + x.encode() for x in labels) + b"\x00"


def set_data_calldata(name: str, key: str, value: bytes) -> bytes:
    """`setData(bytes,string,bytes)` calldata, selector 0xeb4b73bb [E research 05]. The first argument is the name in DNS
    wire form (`dns_encode`), not the namehash."""
    return keccak256(b"setData(bytes,string,bytes)")[:4] + abi_encode(["bytes", "string", "bytes"], [dns_encode(name), key, value])


# --- the three checks --------------------------------------------------------------------------------------

def _context(reader: EnsReader, name: str) -> dict[str, object] | None:
    raw = reader.text(name, "agent-context")
    if not raw:
        return None
    try:
        v = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return v if isinstance(v, dict) else None


def _check_hash(ctx: dict[str, object] | None, running: str, hcs: str) -> Check:
    if ctx is None:
        return Check("policy_hash", False, "agent-context is missing or not JSON")
    ens_hash = ctx.get("policy_hash")
    if not isinstance(ens_hash, str) or not ens_hash:
        return Check("policy_hash", False, "agent-context has no policy_hash")
    if not (ens_hash == hcs == running):
        return Check("policy_hash", False, "ENS, HCS config and running Policy hashes differ")
    return Check("policy_hash", True, "ENS = HCS config = running")


def _check_uaid(ctx: dict[str, object] | None, name: str, hcs_uaid: str, hcs_ens: str | None) -> Check:
    if ctx is None:
        return Check("uaid", False, "agent-context is missing or not JSON")
    u = ctx.get("uaid")
    if not isinstance(u, str) or not u or u != hcs_uaid:
        return Check("uaid", False, "agent-context UAID is not the HCS identity UAID")
    if hcs_ens != name:
        return Check("uaid", False, "the HCS config record does not name this ENS name")
    return Check("uaid", True, "UAID matches and the HCS config names the ENS name")


def _check_consent(reader: EnsReader, name: str, account: str, now: int) -> Check:
    acct = account.lower().removeprefix("0x")
    chain = ACCOUNT_CHAIN_ID
    try:
        listed = reader.data(name, f"accounts[{chain}]")
        if not listed or len(listed) % 32:
            return Check("consent", False, "no accounts list for the Hedera chain")
        words = [listed[i + 12:i + 32].hex() for i in range(0, len(listed), 32)]
        if acct not in words:
            return Check("consent", False, "the trading account is not in the ENS accounts list")
        proof = reader.data(name, f"accounts[{chain}][0x{acct}]")
        if not proof:
            return Check("consent", False, "no consent proof for the trading account")
        expires, sig = abi_decode(["uint256", "bytes"], proof)
        if not now < expires <= now + MAX_EXPIRY_S:
            return Check("consent", False, "the consent has expired or runs over two years")
        td = ens_sig.consent_typed_data(ens_sig.namehash(name), chain, acct, expires)
        signer = ens_sig.recover(ens_sig.consent_digest(td), sig)
    except (ValueError, TypeError, OverflowError, KeyError, DecodingError):  # a malformed record is a failed check, never a crash
        return Check("consent", False, "the consent record is malformed")
    if signer != acct:
        return Check("consent", False, "the signature does not recover to the trading account")
    return Check("consent", True, "consent signature valid for the trading account")


def verify_agent(reader: EnsReader, name: str, *, running_hash: str, hcs_config_hash: str, hcs_uaid: str,
                 hcs_ens: str | None, account: str, now: int) -> list[Check]:
    """The three checks, in order, each fail-closed. `account` is the trading account's EVM address."""
    ctx = _context(reader, name)
    return [_check_hash(ctx, running_hash, hcs_config_hash), _check_uaid(ctx, name, hcs_uaid, hcs_ens),
            _check_consent(reader, name, account, now)]
