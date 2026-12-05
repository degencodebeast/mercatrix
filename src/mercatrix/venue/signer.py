"""The ONLY holder of the private key. Deny by default (R9). Lane 1, tickets 3 and 03w.

The signer signs only seven kinds, each with a fixed target from the allowlist (Policy ids and our HCS topic):
- `token_approve_usdc`: a CryptoApproveAllowance body with exactly one token allowance: USDC to the Prism
  contract, amount == the capital cap (and the request's amount_usd == cap);
- `contract_call_prism`: a ContractCall body to the Prism contract that sends no HBAR;
- `topic_message_submit`: a ConsensusSubmitMessage body to our topic;
- `prism_login_challenge`: the Prism login challenge, a short numeric string [E research 07]. The signer builds
  the signed message itself: Hedera prefix + base64(keccak256(challenge)); low-S raw r||s;
- `prism_order_intent`: the twelve struct words of one Prism order (fact sheet 3.1). The signer parses them,
  checks every field (version 2, chain 295, verifying contract = the allowed target, signer = our key's address,
  BUY only, price inside (0, 1), collateral cap <= the capital cap, deadline in the next hour), builds the
  struct hash and the Hedera message itself, and signs low-S;
- `prism_cancel_intent`: the tx_id UUID text of the order to cancel (fact sheet 4); same message form.
The three Prism kinds need an ECDSA_SECP256K1 key.
- `ens_consent` (ticket 18, R136): the ENSIP-28 EIP-712 `Consent` typed data as canonical JSON, target = the ENS
  name. The guard pins the WHOLE shape (domain fields and chain, only the EIP712Domain and Consent types with
  their exact field lists, node = namehash of the allowed name, account = our key's address, a bounded expiry);
  any other typed data (an EIP-712 permit would move funds) is refused. The signer builds the digest itself. It
  is on the allowlist only when the builder configures it: the allowlist is closed by default.
None of these shapes passes for another.
Each Hedera kind is checked on the body bytes the SDK asks us to sign (TransactionBody), not on the request
label, so a transfer or an account update can never pass as an allowed kind. Every refusal message names the
kind and rule only; it never holds key text.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from google.protobuf.message import DecodeError  # type: ignore[import-untyped]
from hiero_sdk_python import PrivateKey  # type: ignore[import-untyped]
from hiero_sdk_python.crypto.public_key import PublicKey  # type: ignore[import-untyped]
from hiero_sdk_python.hapi.services import transaction_pb2  # type: ignore[import-untyped]

from mercatrix.domain import MICROS_PER_UNIT, Usd, usd_micros
from mercatrix.secrets import Secrets
from mercatrix.venue import ens_sig
from mercatrix.venue import prism_sig as ps

TxKind = Literal["token_approve_usdc", "contract_call_prism", "topic_message_submit", "prism_login_challenge",
                 "prism_order_intent", "prism_cancel_intent", "ens_consent"]
KeyType = Literal["ED25519", "ECDSA_SECP256K1"]

LOGIN_TARGET = "prism"
_ACCOUNT_ID = re.compile(r"^\d+\.\d+\.\d+$")
# L-a: the spec 7.3 fee per transaction is also the most the signer lets a body pay (HBAR drain guard).
TINYBARS_PER_HBAR = 100_000_000
FEE_CAP_TINYBARS: dict[str, int] = {
    "token_approve_usdc": 3 * TINYBARS_PER_HBAR,
    "contract_call_prism": 5 * TINYBARS_PER_HBAR,
    "topic_message_submit": 2 * TINYBARS_PER_HBAR,
}
MAX_GAS = 300_000
PRISM_FUNCTIONS = frozenset({bytes.fromhex("40526e47")})  # cancelAuthorization(uint128) [E research 07]
MAX_CHALLENGE_BYTES = 128
PRISM_ORDER_VERSION = 2
PRISM_CHAIN_ID = 295  # Hedera mainnet [E fact sheet 3]
MAX_ORDER_TTL_S = 3_600
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_PRISM_OFFCHAIN: frozenset[str] = frozenset({"prism_login_challenge", "prism_order_intent", "prism_cancel_intent"})
ENS_MAX_EXPIRY_S = 2 * 365 * 86_400  # ENSIP-28: expiresAt at most two years ahead
_HEX32 = re.compile(r"^0x[0-9a-f]{64}$")
_HEX20 = re.compile(r"^0x[0-9a-fA-F]{40}$")
_TYPED_KEYS = frozenset({"types", "primaryType", "domain", "message"})
_EXPECTED_TYPES = {
    "EIP712Domain": [{"name": n, "type": t} for n, t in ens_sig.DOMAIN_FIELDS],
    "Consent": [{"name": n, "type": t} for n, t in ens_sig.CONSENT_FIELDS],
}


class SignRefused(Exception):
    """No key text in the message."""


@dataclass(frozen=True)
class SignRequest:
    kind: TxKind
    target: str  # token id / contract id / topic id; must match the allowlist entry
    body: bytes
    amount_usd: Usd | None  # approve only: must equal Policy.capital_cap_usd


def _id3(shard: int, realm: int, num: int) -> str:
    return f"{shard}.{realm}.{num}"


class AllowlistSigner:
    """Signs only the six kinds above, each with a fixed target."""

    def __init__(self, secrets: Secrets, allow: dict[TxKind, str], cap: Usd, key_type: KeyType | None = None,
                 *, account_id: str, clock: Callable[[], float] = time.time) -> None:
        if not isinstance(account_id, str) or not _ACCOUNT_ID.match(account_id):
            raise ValueError("AllowlistSigner needs our account id (0.0.x): the payer and approve owner checks")
        self._secrets = secrets  # key from Secrets (R83), never an env read
        self.allow = dict(allow)
        self.cap = cap
        self.key_type = key_type
        self.account_id = account_id  # the payer of every transaction and the approve owner must be this account
        self.key_type_source: Callable[[], KeyType] | None = None  # LIVE: the mirror node's key type, read once
        self._key: PrivateKey | None = None
        self._clock = clock  # order deadline check; tests inject a fixed clock

    def __repr__(self) -> str:
        return f"AllowlistSigner(kinds={sorted(self.allow)})"

    # --- key ----------------------------------------------------------------------------------

    def _private_key(self) -> PrivateKey:
        if self._key is None:
            text = self._secrets.hedera_operator_key
            if not text:
                raise SignRefused("no operator key loaded (HEDERA_OPERATOR_KEY)")
            raw = text.removeprefix("0x")
            if self.key_type is None and self.key_type_source is not None and len(raw) <= 64:
                self.key_type = self.key_type_source()  # a raw 32-byte hex key is ED25519 or ECDSA: ask the chain
            try:
                if len(raw) > 64:  # DER carries its own key type
                    self._key = PrivateKey.from_string_der(raw)
                elif self.key_type == "ECDSA_SECP256K1":
                    self._key = PrivateKey.from_string_ecdsa(raw)
                elif self.key_type == "ED25519":
                    self._key = PrivateKey.from_string_ed25519(raw)
                else:
                    self._key = PrivateKey.from_string(text)
            except Exception:  # noqa: BLE001 - any parse error; the message must not carry key text
                raise SignRefused("operator key did not parse") from None  # never echo the key
        return self._key

    def public_key(self) -> PublicKey:
        return self._private_key().public_key()

    def _ecdsa_key(self) -> PrivateKey:
        key = self._private_key()
        if not key.is_ecdsa():
            raise SignRefused("Prism signatures need an ECDSA_SECP256K1 key")
        return key

    def prism_identity(self) -> tuple[str, str]:
        """(compressed public key hex, EVM address hex 40 chars), both lower case, no 0x. Public values only."""
        pub = self._ecdsa_key().public_key()
        return pub.to_string_ecdsa(), pub.to_evm_address().to_string().removeprefix("0x").lower()

    # --- the check ----------------------------------------------------------------------------

    def check(self, req: SignRequest) -> None:
        """Raises SignRefused unless the request is one of the four allowed kinds with its fixed target."""
        target = self.allow.get(req.kind)
        if not target:
            raise SignRefused(f"kind {req.kind!r} is not on the allowlist")
        if req.target != target:
            raise SignRefused(f"{req.kind}: target {req.target!r} is not the allowed target")
        if req.kind != "token_approve_usdc" and req.amount_usd is not None:
            raise SignRefused(f"{req.kind}: an amount is only allowed on the USDC approve")
        if req.kind == "ens_consent":
            self._check_ens(req, target)
            return
        if req.kind in _PRISM_OFFCHAIN:
            self._check_prism(req, target)
            return
        try:
            body = transaction_pb2.TransactionBody.FromString(req.body)
        except DecodeError:
            raise SignRefused(f"{req.kind}: body is not a Hedera transaction body") from None
        # L1: the node must read exactly what we checked. A field this proto does not know (a newer transaction
        # type) or a non-canonical encoding (a repeated scalar: the last one wins) would differ: refuse both.
        canonical = transaction_pb2.TransactionBody()
        canonical.CopyFrom(body)
        canonical.DiscardUnknownFields()
        if canonical.SerializeToString() != req.body:
            raise SignRefused(f"{req.kind}: body has unknown fields or a non-canonical encoding")
        data = body.WhichOneof("data")
        cap = FEE_CAP_TINYBARS.get(req.kind)
        if cap is not None and body.transactionFee > cap:
            raise SignRefused(f"{req.kind}: transaction fee above the cap ({cap} tinybars, spec 7.3)")
        p = body.transactionID.accountID  # L-b: always checked
        if p.WhichOneof("account") != "accountNum" or _id3(p.shardNum, p.realmNum, p.accountNum) != self.account_id:
            raise SignRefused(f"{req.kind}: the payer is not our account")
        if req.kind == "token_approve_usdc":
            self._check_approve(req, body, data, target)
        elif req.kind == "contract_call_prism":
            if data != "contractCall":
                raise SignRefused(f"contract_call_prism: body is {data}, not a contract call")
            c = body.contractCall.contractID
            if c.WhichOneof("contract") != "contractNum" or _id3(c.shardNum, c.realmNum, c.contractNum) != target:
                raise SignRefused("contract_call_prism: other contract")
            if body.contractCall.amount != 0:
                raise SignRefused("contract_call_prism: a contract call may not send HBAR")
            if body.contractCall.gas > MAX_GAS:
                raise SignRefused(f"contract_call_prism: gas above the cap ({MAX_GAS})")
            if body.contractCall.functionParameters[:4] not in PRISM_FUNCTIONS:
                raise SignRefused("contract_call_prism: function not allowed (only cancelAuthorization)")
        elif req.kind == "topic_message_submit":
            if data != "consensusSubmitMessage":
                raise SignRefused(f"topic_message_submit: body is {data}, not a topic message")
            t = body.consensusSubmitMessage.topicID
            if _id3(t.shardNum, t.realmNum, t.topicNum) != target:
                raise SignRefused("topic_message_submit: other topic")

    def _check_ens(self, req: SignRequest, name: str) -> None:
        """R136: only the exact ENSIP-28 Consent typed data for the allowed name and our key's address."""
        try:
            td = ens_sig.parse_typed_data(req.body)
        except ValueError as e:
            raise SignRefused(f"ens_consent: {e}") from None
        if ens_sig.typed_data_bytes(td) != req.body:
            raise SignRefused("ens_consent: typed data must be in the canonical JSON form")
        if set(td) != _TYPED_KEYS or td["primaryType"] != "Consent":
            raise SignRefused("ens_consent: only the Consent typed data (no other keys, no other primary type)")
        if td["types"] != _EXPECTED_TYPES:
            raise SignRefused("ens_consent: types must be exactly EIP712Domain and Consent with the ENSIP-28 fields")
        d, m = td["domain"], td["message"]
        if not isinstance(d, dict) or set(d) != {"name", "version", "chainId"}:
            raise SignRefused("ens_consent: the domain must hold exactly name, version and chainId")
        if d["name"] != ens_sig.DOMAIN_NAME or d["version"] != ens_sig.DOMAIN_VERSION:
            raise SignRefused("ens_consent: domain name or version is not the ENSIP-28 one")
        if type(d["chainId"]) is not int or d["chainId"] != ens_sig.SEPOLIA_CHAIN_ID:
            raise SignRefused("ens_consent: domain chain id must be Sepolia (11155111)")
        if not isinstance(m, dict) or set(m) != {"node", "accountChainId", "account", "expiresAt"}:
            raise SignRefused("ens_consent: the message must hold exactly node, accountChainId, account, expiresAt")
        if not isinstance(m["node"], str) or not _HEX32.match(m["node"]) or m["node"] != "0x" + ens_sig.namehash(name).hex():
            raise SignRefused("ens_consent: node is not the namehash of the allowed name")
        if type(m["accountChainId"]) is not int or m["accountChainId"] != ens_sig.HEDERA_CHAIN_ID:
            raise SignRefused("ens_consent: account chain id must be 295")
        if not isinstance(m["account"], str) or not _HEX20.match(m["account"]):
            raise SignRefused("ens_consent: account must be a 20-byte address")
        if m["account"][2:].lower() != self.prism_identity()[1]:  # also needs an ECDSA key
            raise SignRefused("ens_consent: account is not our key's address")
        exp = m["expiresAt"]
        now = self._clock()
        if type(exp) is not int or not now < exp <= now + ENS_MAX_EXPIRY_S:
            raise SignRefused("ens_consent: expiresAt must be in the future and within two years")

    def _check_prism(self, req: SignRequest, target: str) -> None:
        if req.kind == "prism_login_challenge":
            if not (0 < len(req.body) <= MAX_CHALLENGE_BYTES and req.body.isdigit()):
                raise SignRefused("prism_login_challenge: the challenge must be a short numeric string")
        elif req.kind == "prism_cancel_intent":
            if not _UUID.fullmatch(req.body.decode("ascii", "replace")):
                raise SignRefused("prism_cancel_intent: tx_id must be a lower-case UUID")
        else:
            self._check_order(req, target)
        self._ecdsa_key()

    def _check_order(self, req: SignRequest, target: str) -> None:
        try:
            a = ps.parse_order_words(req.body)
        except ValueError as e:
            raise SignRefused(f"prism_order_intent: {e}") from None
        _, mine = self.prism_identity()
        rules = (
            (a.version == PRISM_ORDER_VERSION, "version must be 2"),
            (a.chain_id == PRISM_CHAIN_ID, "chain id must be 295"),
            (a.verifying_contract == target, "verifying contract is not the allowed target"),
            (a.signer == mine, "signer address is not our key's address"),
            (a.market_id != "00000000-0000-0000-0000-000000000000", "market id is zero"),
            (a.tx_id != "00000000-0000-0000-0000-000000000000", "tx_id is zero"),
            (a.side in (0, 1), "side must be 0 (YES) or 1 (NO)"),
            (a.action == 0, "action must be 0 (BUY)"),
            (0 < a.limit_yes_price < MICROS_PER_UNIT, "limit price must be inside (0, 1)"),
            (a.qty_shares > 0, "quantity must be positive"),
            (0 < a.collateral_cap <= usd_micros(self.cap), "collateral cap must be positive and within the capital cap"),
        )
        for ok, why in rules:
            if not ok:
                raise SignRefused(f"prism_order_intent: {why}")
        now = self._clock()
        if not now < a.deadline <= now + MAX_ORDER_TTL_S:
            raise SignRefused("prism_order_intent: deadline must be in the next hour")

    def _check_approve(self, req: SignRequest, body: transaction_pb2.TransactionBody, data: str | None,
                       token: str) -> None:
        cap = usd_micros(self.cap)
        if req.amount_usd is None or usd_micros(req.amount_usd) != cap:
            raise SignRefused("token_approve_usdc: amount must equal the capital cap")
        if data != "cryptoApproveAllowance":
            raise SignRefused(f"token_approve_usdc: body is {data}, not an allowance approve")
        a = body.cryptoApproveAllowance
        if len(a.cryptoAllowances) or len(a.nftAllowances) or len(a.tokenAllowances) != 1:
            raise SignRefused("token_approve_usdc: exactly one token allowance, nothing else")
        ta = a.tokenAllowances[0]
        if _id3(ta.tokenId.shardNum, ta.tokenId.realmNum, ta.tokenId.tokenNum) != token:
            raise SignRefused("token_approve_usdc: other token")
        ow = ta.owner  # L-b: always checked
        if ow.WhichOneof("account") != "accountNum" or _id3(ow.shardNum, ow.realmNum, ow.accountNum) != self.account_id:
            raise SignRefused("token_approve_usdc: the owner is not our account")
        sp = ta.spender
        spender = self.allow.get("contract_call_prism", "")
        if sp.WhichOneof("account") != "accountNum" or _id3(sp.shardNum, sp.realmNum, sp.accountNum) != spender:
            raise SignRefused("token_approve_usdc: spender is not the Prism contract")
        if ta.amount != cap * 1_000_000 // MICROS_PER_UNIT:  # USDC has 6 decimals: micro-USD == base units
            raise SignRefused("token_approve_usdc: body amount must equal the capital cap")

    def sign(self, req: SignRequest) -> bytes:
        self.check(req)
        if req.kind == "ens_consent":  # the digest is built here from the checked typed data
            digest = ens_sig.consent_digest(ens_sig.parse_typed_data(req.body))
            return ens_sig.sign_digest(self._ecdsa_key().to_bytes_ecdsa_raw(), digest)
        if req.kind in _PRISM_OFFCHAIN:  # the message is built here from the checked body, never taken from the caller
            if req.kind == "prism_login_challenge":
                message = ps.login_message(req.body.decode("ascii"))
            elif req.kind == "prism_cancel_intent":
                message = ps.cancel_message(req.body.decode("ascii"))
            else:
                message = ps.order_message(req.body)
            return ps.low_s(self._ecdsa_key().sign(message))  # the SDK signs keccak256(message) and does not force low-S
        return self._private_key().sign(req.body)
