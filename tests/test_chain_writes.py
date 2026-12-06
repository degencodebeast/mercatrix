"""HieroChain writes through the injected Hedera client seam (controller Q-03-4). A fake client records the
signed transaction bodies offline; the signer key is a throwaway made here; nothing reaches a network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import LIVE_POLICY
from hiero_sdk_python import AccountId, Hbar, PrivateKey, ResponseCode
from hiero_sdk_python.hapi.sdk.transaction_list_pb2 import TransactionList
from hiero_sdk_python.hapi.services import transaction_contents_pb2, transaction_pb2
from test_live_startup import _rt

from mercatrix import ops
from mercatrix.domain import IntentId, Usd
from mercatrix.policy import load_policy
from mercatrix.secrets import Secrets
from mercatrix.venue.chain import HieroChain
from mercatrix.venue.signer import AllowlistSigner

ACCT = "0.0.10976519"
PRISM = "0.0.10942279"
USDC = "0.0.456858"
TOPIC = "0.0.11735488"


class _Node:
    def __init__(self, n: int) -> None:
        self._account_id = AccountId(0, 0, n)


class _Network:
    nodes = (_Node(3),)


class _Receipt:
    status = ResponseCode.SUCCESS
    topic_sequence_number = 7


class FakeHederaClient:
    """Offline stand-in for the SDK client: freeze uses its node list; submit records the signed body."""

    network = _Network()

    def __init__(self) -> None:
        self.bodies: list[transaction_pb2.TransactionBody] = []
        self.sig_counts: list[int] = []

    def submit(self, tx: Any) -> _Receipt:
        (t,) = TransactionList.FromString(tx.to_bytes()).transaction_list  # one node: one signed transaction
        signed = transaction_contents_pb2.SignedTransaction.FromString(t.signedTransactionBytes)
        self.bodies.append(transaction_pb2.TransactionBody.FromString(signed.bodyBytes))
        self.sig_counts.append(len(signed.sigMap.sigPair))
        return _Receipt()


def _signer() -> tuple[AllowlistSigner, PrivateKey]:
    k = PrivateKey.generate("ed25519")  # throwaway, in memory only
    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=k.to_string_der()),
                        {"token_approve_usdc": USDC, "contract_call_prism": PRISM, "topic_message_submit": TOPIC},
                        Usd(4.0), key_type="ED25519", account_id=ACCT)
    return s, k


def _chain(client: FakeHederaClient) -> HieroChain:
    signer, _ = _signer()
    return HieroChain("mainnet", ACCT, "https://mirror.invalid", USDC, PRISM, Usd(4.0), signer, 5.0,
                      transport=httpx.MockTransport(lambda r: httpx.Response(404)), client_factory=lambda: client)


def _id(x: Any, num: str) -> str:
    return f"{x.shardNum}.{x.realmNum}.{getattr(x, num)}"


def test_approve_tx_body(no_network: None) -> None:
    client = FakeHederaClient()
    r = _chain(client).approve_usdc(Usd(4.0))
    assert r.status == "SUCCESS" and r.tx.startswith(ACCT + "@")
    (body,) = client.bodies
    assert body.WhichOneof("data") == "cryptoApproveAllowance"
    (ta,) = body.cryptoApproveAllowance.tokenAllowances
    assert _id(ta.tokenId, "tokenNum") == USDC and _id(ta.spender, "accountNum") == PRISM
    assert ta.amount == 4_000_000  # the R115 USD 4 cap in USDC units (6 decimals)
    assert _id(body.transactionID.accountID, "accountNum") == ACCT  # payer = the agent account
    assert body.transactionFee == Hbar(3).to_tinybars()  # spec 7.3: set per transaction
    assert client.sig_counts == [1]


def test_cancel_authorization_tx_body(no_network: None) -> None:
    client = FakeHederaClient()
    intent = IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")
    assert _chain(client).cancel_authorization(intent).status == "SUCCESS"
    (body,) = client.bodies
    assert body.WhichOneof("data") == "contractCall"
    c = body.contractCall
    assert _id(c.contractID, "contractNum") == PRISM and c.amount == 0 and c.gas == 300_000
    assert c.functionParameters == bytes.fromhex("40526e47") + int(intent.replace("-", ""), 16).to_bytes(32, "big")
    assert _id(body.transactionID.accountID, "accountNum") == ACCT
    assert body.transactionFee == Hbar(5).to_tinybars()


def test_hcs_submit_tx_body(no_network: None) -> None:
    client = FakeHederaClient()
    record = json.dumps({"k": "hold", "code": "stub"}, separators=(",", ":")).encode()
    r, seq = _chain(client).hcs_submit(TOPIC, record, 5.0)
    assert r.status == "SUCCESS" and seq == 7
    (body,) = client.bodies
    assert body.WhichOneof("data") == "consensusSubmitMessage"
    assert _id(body.consensusSubmitMessage.topicID, "topicNum") == TOPIC
    assert body.consensusSubmitMessage.message == record
    assert _id(body.transactionID.accountID, "accountNum") == ACCT
    assert body.transactionFee == Hbar(2).to_tinybars()


def test_refused_body_is_never_submitted(no_network: None) -> None:
    """A write the signer refuses (other topic) is FAILED and never reaches the client."""
    client = FakeHederaClient()
    r, seq = _chain(client).hcs_submit("0.0.7", b"x", 5.0)
    assert (r.status, seq) == ("FAILED", None) and client.bodies == []


def test_ops_approve_through_the_client_seam(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            no_network: None) -> None:
    """`ops approve` in LIVE builds the real HieroChain through make_venue; the fake client gets one approve."""
    client = FakeHederaClient()
    key = PrivateKey.generate("ed25519")  # throwaway
    mirror = httpx.MockTransport(lambda r: httpx.Response(200, json={"key": {"_type": "ED25519"}}))
    p, _ = load_policy(str(LIVE_POLICY))
    rt = _rt(tmp_path, "LIVE")
    lines: list[str] = []
    r = ops.ops_approve(rt, p, Secrets(role="kit", hedera_operator_key=key.to_string_der()), Usd(4.0), True,
                        out=lines.append, mirror_transport=mirror, hedera_client_factory=lambda: client)
    assert r.status == "SUCCESS"
    (body,) = client.bodies
    assert body.cryptoApproveAllowance.tokenAllowances[0].amount == 4_000_000
    assert _id(body.transactionID.accountID, "accountNum") == rt.account_id  # payer = the agent account
    assert lines[0].startswith("approve SUCCESS tx ") and key.to_string_der() not in "".join(lines)


# --- ticket 30 item 1: step 1 waits for its Hedera receipt ----------------------------------------------


def test_sdk_default_waits_for_the_receipt() -> None:
    """The installed SDK's Transaction.execute waits for consensus and returns the receipt by default."""
    import inspect

    from hiero_sdk_python.transaction.transaction import Transaction  # type: ignore[import-untyped]

    assert inspect.signature(Transaction.execute).parameters["wait_for_receipt"].default is True


def test_production_submit_asks_for_the_receipt() -> None:
    """SdkHederaClient.submit passes only the client: no wait_for_receipt=False, no early return."""
    from mercatrix.venue.chain import SdkHederaClient

    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    class Tx:
        def execute(self, *a: Any, **k: Any) -> str:
            calls.append((a, k))
            return "receipt"

    sdk = object.__new__(SdkHederaClient)
    sdk._client = "the-client"  # type: ignore[attr-defined]
    assert sdk.submit(Tx()) == "receipt"
    assert calls == [(("the-client",), {})]


@pytest.mark.parametrize(("receipt_status", "expect"), [
    (ResponseCode.SUCCESS, "SUCCESS"), (ResponseCode.CONTRACT_REVERT_EXECUTED, "FAILED"),
    (ResponseCode.INSUFFICIENT_TX_FEE, "FAILED"),
])
def test_cancel_authorization_result_is_the_receipt_status(receipt_status: Any, expect: str,
                                                           no_network: None) -> None:
    """Step 1 is SUCCESS only when the consensus receipt says SUCCESS; any other receipt is FAILED."""

    class Client(FakeHederaClient):
        def submit(self, tx: Any) -> Any:
            super().submit(tx)
            r = _Receipt()
            r.status = receipt_status  # type: ignore[misc]
            return r

    intent = IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")
    assert _chain(Client()).cancel_authorization(intent).status == expect


def test_cancel_authorization_error_while_waiting_is_unknown_not_success(no_network: None) -> None:
    """A timeout or error while waiting for the receipt: UNKNOWN (the caller checks the mirror, never a blind retry)."""

    class Client(FakeHederaClient):
        def submit(self, tx: Any) -> Any:
            raise TimeoutError("waiting for the receipt")

    intent = IntentId("01a21f85-7676-7505-957a-962e3c1ac61c")
    assert _chain(Client()).cancel_authorization(intent).status == "UNKNOWN"
