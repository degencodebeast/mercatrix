"""Hedera side. Real = hiero-sdk-python 0.3.0 for writes, the mirror node REST API for reads. Lane 1, ticket 3.

Writes sign ONLY through the AllowlistSigner: the SDK client gets the signer as its operator callback, so every
body the SDK signs passes the signer's body check (R9). Reads are plain GETs (R111, tested on recorded replies).
Balances and the allowance come from the mirror node only (spec 7.3: node balance queries get BUSY).
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Literal, Protocol

import httpx

from mercatrix.domain import MICROS_PER_UNIT, IntentId, TxId, TxResult, Usd, usd_micros

if TYPE_CHECKING:
    from mercatrix.venue.signer import AllowlistSigner


class Chain(Protocol):
    def approve_usdc(self, amount: Usd) -> TxResult: ...
    def cancel_authorization(self, intent: IntentId) -> TxResult: ...
    def settle_take(self, take_payload: bytes) -> TxResult: ...  # below the cut line
    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]: ...
    def usdc_balance(self) -> Usd: ...
    def usdc_allowance(self) -> Usd: ...
    def hbar_balance(self) -> float: ...
    def key_type(self) -> Literal["ED25519", "ECDSA_SECP256K1"]: ...
    def topic_messages(self, topic: str, after_seq: int | None) -> Sequence[bytes]: ...
    def fee_per_message_hbar(self, topic: str, last_n: int) -> float: ...


_FAILED = TxResult(tx=TxId(""), status="FAILED")

CANCEL_AUTHORIZATION_SELECTOR = bytes.fromhex("40526e47")  # cancelAuthorization(uint128) [E research 07]
TINYBARS_PER_HBAR = 100_000_000
# keccak("AuthorizationCanceled(address,uint128)"); topic1 = the account, topic2 = the uint128 intent id [E: B6 mirror]
AUTHORIZATION_CANCELED_TOPIC0 = "0x198e8911cca8847883fa59f7db0c62b3f9bac9ef1d18338d972a3e891a7c5e28"


class StubChain:
    """Safe: no write leaves the process; every write FAILED; balances zero."""

    def approve_usdc(self, amount: Usd) -> TxResult:
        return _FAILED

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        return _FAILED

    def settle_take(self, take_payload: bytes) -> TxResult:
        return _FAILED

    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]:
        return _FAILED, None

    def usdc_balance(self) -> Usd:
        return Usd(0.0)

    def usdc_allowance(self) -> Usd:
        return Usd(0.0)

    def hbar_balance(self) -> float:
        return 0.0

    def key_type(self) -> Literal["ED25519", "ECDSA_SECP256K1"]:
        return "ED25519"

    def topic_messages(self, topic: str, after_seq: int | None) -> Sequence[bytes]:
        return []

    def fee_per_message_hbar(self, topic: str, last_n: int) -> float:
        return 0.0


# --- transaction bodies (protobuf), shared by FakeChain and the signer tests -------------------


def _ids(text: str) -> tuple[int, int, int]:
    s, r, n = (int(x) for x in text.split("."))
    return s, r, n


def _payer(body: object, payer: str | None) -> None:
    if payer is not None:
        s, r, n = _ids(payer)
        body.transactionID.accountID.shardNum = s  # type: ignore[attr-defined]
        body.transactionID.accountID.realmNum = r  # type: ignore[attr-defined]
        body.transactionID.accountID.accountNum = n  # type: ignore[attr-defined]


def approve_body(token: str, owner: str, spender: str, amount_base_units: int, payer: str | None = None) -> bytes:
    """The payer is the owner unless given (our account pays for its own approve)."""
    """A CryptoApproveAllowance TransactionBody with one token allowance (the B4 shape)."""
    from hiero_sdk_python.hapi.services import basic_types_pb2 as bt  # type: ignore[import-untyped]
    from hiero_sdk_python.hapi.services import crypto_approve_allowance_pb2 as ca  # type: ignore[import-untyped]
    from hiero_sdk_python.hapi.services import transaction_pb2  # type: ignore[import-untyped]

    ts, tr, tn = _ids(token)
    os_, or_, on = _ids(owner)
    ss, sr, sn = _ids(spender)
    allowance = ca.TokenAllowance(
        tokenId=bt.TokenID(shardNum=ts, realmNum=tr, tokenNum=tn),
        owner=bt.AccountID(shardNum=os_, realmNum=or_, accountNum=on),
        spender=bt.AccountID(shardNum=ss, realmNum=sr, accountNum=sn),
        amount=amount_base_units,
    )
    body = transaction_pb2.TransactionBody(
        cryptoApproveAllowance=ca.CryptoApproveAllowanceTransactionBody(tokenAllowances=[allowance])
    )
    _payer(body, payer or owner)
    return body.SerializeToString()


def contract_call_body(contract: str, params: bytes, amount_tinybars: int = 0, payer: str | None = None) -> bytes:
    from hiero_sdk_python.hapi.services import basic_types_pb2 as bt  # type: ignore[import-untyped]
    from hiero_sdk_python.hapi.services import contract_call_pb2 as cc  # type: ignore[import-untyped]
    from hiero_sdk_python.hapi.services import transaction_pb2  # type: ignore[import-untyped]

    s, r, n = _ids(contract)
    body = transaction_pb2.TransactionBody(contractCall=cc.ContractCallTransactionBody(
        contractID=bt.ContractID(shardNum=s, realmNum=r, contractNum=n), gas=300_000, amount=amount_tinybars,
        functionParameters=params,
    ))
    _payer(body, payer)
    return body.SerializeToString()


def topic_submit_body(topic: str, message: bytes, payer: str | None = None) -> bytes:
    from hiero_sdk_python.hapi.services import basic_types_pb2 as bt  # type: ignore[import-untyped]
    from hiero_sdk_python.hapi.services import consensus_submit_message_pb2 as cs  # type: ignore[import-untyped]
    from hiero_sdk_python.hapi.services import transaction_pb2  # type: ignore[import-untyped]

    s, r, n = _ids(topic)
    body = transaction_pb2.TransactionBody(consensusSubmitMessage=cs.ConsensusSubmitMessageTransactionBody(
        topicID=bt.TopicID(shardNum=s, realmNum=r, topicNum=n), message=message,
    ))
    _payer(body, payer)
    return body.SerializeToString()


def cancel_authorization_params(intent: IntentId) -> bytes:
    """cancelAuthorization(uint128 txId): the UUID's 128 bits as one ABI word [E research 07 selector]."""
    value = int(intent.replace("-", ""), 16)
    return CANCEL_AUTHORIZATION_SELECTOR + value.to_bytes(32, "big")


def usdc_base_units(amount: Usd) -> int:
    """USDC has 6 decimals, so base units == micro-USD (R129 money rule)."""
    return usd_micros(amount)


# --- the real adapter -----------------------------------------------------------------------


class HederaClient(Protocol):
    """The SDK seam (controller Q-03-4). `network.nodes` lets a transaction freeze; `submit` sends a frozen,
    signed transaction and returns its receipt. Tests inject a fake that records the bodies offline."""

    network: Any

    def submit(self, tx: Any) -> Any: ...


class SdkHederaClient:
    """Production: hiero-sdk-python's Client for the RuntimeConfig network. Built at the first write only (the
    SDK fetches the address book when it is built). It holds no key: every signature comes from the signer."""

    def __init__(self, network: Literal["mainnet", "testnet"]) -> None:
        from hiero_sdk_python import Client  # type: ignore[import-untyped]

        self._client = Client.for_mainnet() if network == "mainnet" else Client.for_testnet()
        self.network = self._client.network

    def submit(self, tx: Any) -> Any:
        return tx.execute(self._client)


class MirrorError(RuntimeError):
    """A mirror node read failed (status or shape). Holds the path and status only."""


class HieroChain:
    """Real chain. Reads: mirror node GETs through `http` (MockTransport in tests). Writes: hiero SDK with the
    signer as the operator callback; the SDK client is built only at the first write (it fetches the address
    book from the network when built, so no test builds it)."""

    def __init__(
        self,
        network: Literal["mainnet", "testnet"],
        account_id: str,
        mirror_base_url: str,
        usdc_token_id: str,
        prism_contract_id: str,
        cap: Usd,
        signer: AllowlistSigner,
        timeout_s: float,
        transport: httpx.BaseTransport | None = None,
        client_factory: Callable[[], HederaClient] | None = None,
    ) -> None:
        self.network = network
        self.account_id = account_id
        self.usdc_token_id = usdc_token_id
        self.prism_contract_id = prism_contract_id
        self.cap = cap
        self.signer = signer
        self.timeout_s = timeout_s
        self._http = httpx.Client(base_url=mirror_base_url.rstrip("/"), timeout=timeout_s, transport=transport)
        self._client_factory = client_factory
        self._client: HederaClient | None = None
        self._last_receipt: Any = None

    # --- mirror reads (R111) ------------------------------------------------------------------

    def _get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        r = self._http.get(path, params=params)
        if r.status_code != 200:
            raise MirrorError(f"mirror GET {path.split('?')[0]} -> HTTP {r.status_code}")
        data = r.json()
        if not isinstance(data, dict):
            raise MirrorError(f"mirror GET {path.split('?')[0]}: not a JSON object")
        return data

    def _pages(self, path: str, params: dict[str, str] | None, key: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        data = self._get(path, params)
        for _ in range(1000):  # links.next paging; a hard stop against a loop
            out += list(data.get(key) or [])
            nxt = (data.get("links") or {}).get("next")
            if not nxt:
                return out
            data = self._get(nxt)
        raise MirrorError(f"mirror GET {path}: too many pages")

    def _account(self) -> dict[str, Any]:
        return self._get(f"/api/v1/accounts/{self.account_id}")

    def usdc_balance(self) -> Usd:
        rows = self._pages(f"/api/v1/accounts/{self.account_id}/tokens", {"token.id": self.usdc_token_id}, "tokens")
        units = sum(int(t["balance"]) for t in rows if t.get("token_id") == self.usdc_token_id)
        return Usd(units / MICROS_PER_UNIT)

    def usdc_allowance(self) -> Usd:
        rows = self._pages(f"/api/v1/accounts/{self.account_id}/allowances/tokens", None, "allowances")
        units = sum(
            int(a["amount"]) for a in rows
            if a.get("token_id") == self.usdc_token_id and a.get("spender") == self.prism_contract_id
        )
        return Usd(units / MICROS_PER_UNIT)

    def hbar_balance(self) -> float:
        return int(self._account()["balance"]["balance"]) / TINYBARS_PER_HBAR

    def key_type(self) -> Literal["ED25519", "ECDSA_SECP256K1"]:
        t = (self._account().get("key") or {}).get("_type")
        if t == "ED25519":
            return "ED25519"
        if t == "ECDSA_SECP256K1":
            return "ECDSA_SECP256K1"
        raise MirrorError(f"account key type {t!r} is not ED25519 or ECDSA_SECP256K1")

    def topic_messages(self, topic: str, after_seq: int | None) -> Sequence[bytes]:
        params = {"limit": "100", "order": "asc"}
        if after_seq is not None:
            params["sequencenumber"] = f"gt:{after_seq}"
        rows = self._pages(f"/api/v1/topics/{topic}/messages", params, "messages")
        return [base64.b64decode(m["message"]) for m in rows]

    def fee_per_message_hbar(self, topic: str, last_n: int) -> float:
        """R46: the mean fee (HBAR) the network charged for our last `last_n` submit-message transactions to `topic`,
        from the mirror node's `charged_tx_fee` (tinybars). No such transaction: MirrorError (unknown is not zero)."""
        rows = self._get("/api/v1/transactions", {
            "account.id": self.account_id, "transactiontype": "consensussubmitmessage", "order": "desc",
            "limit": str(max(1, min(last_n, 100)))}).get("transactions") or []
        fees = [int(t["charged_tx_fee"]) for t in rows if t.get("entity_id") == topic]
        if not fees:
            raise MirrorError("no submit-message transaction for the topic: the fee is unknown")
        return sum(fees) / len(fees) / TINYBARS_PER_HBAR

    def authorization_canceled(self, intent: IntentId, step1_tx: TxId) -> bool:
        """Ticket 30: does the mirror show our step-1 contract call with the intent in its logs (the
        AuthorizationCanceled event)? One read-only GET by transaction id. 404 (not indexed yet), any other status
        or bad JSON: False ("not seen yet"). A timeout or connection error propagates (the caller stops polling for
        this tick). A SUCCESS result with a log whose topic0 is AuthorizationCanceled and
        whose topic2 is exactly our intent, left-padded to 32 bytes [E: the real B6 mirror reply]."""
        if "@" not in step1_tx:
            return False
        payer, ts = str(step1_tx).split("@", 1)
        sec, _, nanos = ts.partition(".")
        try:
            data = self._get(f"/api/v1/contracts/results/{payer}-{sec}-{nanos.zfill(9)}")
        except (MirrorError, ValueError):  # 404 (not indexed yet), any other status, bad JSON: not seen yet
            return False  # a timeout or connection error is NOT caught here: the caller counts it and stops polling
        if str(data.get("result")) != "SUCCESS":
            return False
        want = "0x" + intent.replace("-", "").lower().rjust(64, "0")  # topic2: the uint128 id, left-padded
        for log in data.get("logs") or []:
            topics = [str(t).lower() for t in log.get("topics") or []]
            if len(topics) >= 3 and topics[0] == AUTHORIZATION_CANCELED_TOPIC0 and topics[2] == want:
                return True
        return False

    # --- writes (sign only through the signer) ------------------------------------------------

    def _hedera(self) -> HederaClient:
        if self._client is None:
            self._client = self._client_factory() if self._client_factory else SdkHederaClient(self.network)
        return self._client

    def _run(self, tx: Any, kind: str, target: str, amount: Usd | None) -> TxResult:
        """Payer = our account; freeze; sign through the signer (it checks the body bytes, R9); submit through
        the client seam; check the receipt. A refused signature is FAILED and nothing is submitted. An exception
        from submit is an UNKNOWN result: check the mirror node before any retry (never retry blind)."""
        from hiero_sdk_python import AccountId, ResponseCode, TransactionId  # type: ignore[import-untyped]

        from mercatrix.venue.signer import SignRefused, SignRequest

        client = self._hedera()
        tx.set_transaction_id(TransactionId.generate(AccountId.from_string(self.account_id)))
        tx.freeze_with(client)
        tx_id = TxId(str(tx.transaction_id))

        def sign(body: bytes) -> bytes:
            return self.signer.sign(SignRequest(kind=kind, target=target, body=body, amount_usd=amount))  # type: ignore[arg-type]

        try:
            tx.sign_with(self.signer.public_key(), sign)
        except SignRefused:
            return TxResult(tx=tx_id, status="FAILED")
        try:
            receipt = client.submit(tx)
        except Exception:  # noqa: BLE001 - after the send any error is an unknown result
            return TxResult(tx=tx_id, status="UNKNOWN")
        self._last_receipt = receipt
        ok = receipt.status == ResponseCode.SUCCESS
        return TxResult(tx=tx_id, status="SUCCESS" if ok else "FAILED")

    def approve_usdc(self, amount: Usd) -> TxResult:
        """B4: USDC allowance to the Prism contract, amount == the capital cap (the signer checks it again)."""
        if usd_micros(amount) != usd_micros(self.cap):
            return _FAILED
        from hiero_sdk_python import AccountAllowanceApproveTransaction, AccountId, Hbar, TokenId  # type: ignore[import-untyped]

        tx = AccountAllowanceApproveTransaction().approve_token_allowance(
            TokenId.from_string(self.usdc_token_id), AccountId.from_string(self.account_id),
            AccountId.from_string(self.prism_contract_id), usdc_base_units(amount),
        )
        tx.transaction_fee = Hbar(3)  # the 1 HBAR default is too low on mainnet [E research 06]
        return self._run(tx, "token_approve_usdc", self.usdc_token_id, amount)

    def cancel_authorization(self, intent: IntentId) -> TxResult:
        from hiero_sdk_python import ContractExecuteTransaction, ContractId, Hbar  # type: ignore[import-untyped]

        tx = (ContractExecuteTransaction().set_contract_id(ContractId.from_string(self.prism_contract_id))
              .set_gas(300_000).set_function_parameters(cancel_authorization_params(intent)))
        tx.transaction_fee = Hbar(5)
        return self._run(tx, "contract_call_prism", self.prism_contract_id, None)

    def settle_take(self, take_payload: bytes) -> TxResult:
        return _FAILED  # below the cut line: Take settlement is not built

    def hcs_submit(self, topic: str, message: bytes, timeout_s: float) -> tuple[TxResult, int | None]:
        from hiero_sdk_python import Hbar, TopicId, TopicMessageSubmitTransaction  # type: ignore[import-untyped]

        tx = TopicMessageSubmitTransaction().set_topic_id(TopicId.from_string(topic)).set_message(message)
        tx.transaction_fee = Hbar(2)  # spec 7.3: set per transaction (the SDK default, made explicit)
        self._last_receipt = None
        r = self._run(tx, "topic_message_submit", topic, None)
        seq = getattr(self._last_receipt, "topic_sequence_number", None) if r.status == "SUCCESS" else None
        return r, seq if isinstance(seq, int) and seq > 0 else None
