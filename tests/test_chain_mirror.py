"""R111: HieroChain mirror-node reads on recorded public replies; R99 AccountNormalizer; one endpoint module."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest
from conftest import REPO_ROOT

from mercatrix.domain import IntentId, Usd
from mercatrix.policy import Policy, policy_hash
from mercatrix.secrets import Secrets
from mercatrix.venue.accounts import AccountNormalizer
from mercatrix.venue.chain import HieroChain, cancel_authorization_params
from mercatrix.venue.signer import AllowlistSigner

FIX = Path(__file__).parent / "fixtures" / "r111"
ACCT = "0.0.10976519"
TOPIC = "0.0.11735488"


def _fixture(name: str) -> dict[str, object]:
    return json.loads((FIX / name).read_text())


class Mirror:
    """Routes recorded mirror replies by path and query; records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.URL] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req.url)
        path, q = req.url.path, dict(req.url.params)
        if path == f"/api/v1/accounts/{ACCT}":
            return httpx.Response(200, json=_fixture("mirror_mainnet_account.json"))
        if path == f"/api/v1/accounts/{ACCT}/tokens" and q.get("token.id") == "0.0.456858":
            return httpx.Response(200, json=_fixture("mirror_mainnet_account_tokens_usdc.json"))
        if path == f"/api/v1/accounts/{ACCT}/allowances/tokens":
            return httpx.Response(200, json=_fixture("mirror_mainnet_allowances_tokens.json"))
        if path == f"/api/v1/topics/{TOPIC}/messages":
            if "timestamp" in q:  # the links.next of page 1
                assert q["timestamp"] == "gt:1796421659.227494025"
                return httpx.Response(200, json=_fixture("mirror_testnet_topic_messages_page2.json"))
            return httpx.Response(200, json=_fixture("mirror_testnet_topic_messages_page1.json"))
        return httpx.Response(404, json={"_status": {"messages": [{"message": "Not found"}]}})


def _chain(m: Mirror) -> HieroChain:
    signer = AllowlistSigner(Secrets(role="agent"), {}, Usd(4.0), account_id=ACCT)
    return HieroChain("mainnet", ACCT, "https://mirror.invalid", "0.0.456858", "0.0.10942279", Usd(4.0), signer,
                      5.0, transport=httpx.MockTransport(m))


def test_hiero_mirror_reads_fixtures(no_network: None) -> None:
    m = Mirror()
    c = _chain(m)
    assert c.usdc_balance() == pytest.approx(1.435322)
    assert c.usdc_allowance() == pytest.approx(1.0)  # spender 0.0.10942279, USDC
    assert c.hbar_balance() == pytest.approx(27.43175555)
    assert c.key_type() == "ECDSA_SECP256K1"
    msgs = c.topic_messages(TOPIC, None)
    assert msgs == [b'{"kind":"hold","proto":"p4","ts":1796421658}']
    # paging: page 1 then its links.next, then stop (next is null)
    topic_reqs = [u for u in m.requests if u.path.endswith("/messages")]
    assert len(topic_reqs) == 2
    assert dict(topic_reqs[0].params) == {"limit": "100", "order": "asc"}


def test_topic_messages_after_seq_query(no_network: None) -> None:
    m = Mirror()
    _chain(m).topic_messages(TOPIC, 41)
    assert dict(m.requests[0].params)["sequencenumber"] == "gt:41"


def test_mirror_error_names_status_only(no_network: None) -> None:
    c = HieroChain("mainnet", "0.0.5", "https://mirror.invalid", "0.0.456858", "0.0.10942279", Usd(4.0),
                   AllowlistSigner(Secrets(role="agent"), {}, Usd(4.0), account_id=ACCT), 5.0, transport=httpx.MockTransport(Mirror()))
    with pytest.raises(RuntimeError, match="HTTP 404"):
        c.hbar_balance()


def test_approve_other_than_cap_never_builds_a_client(no_network: None) -> None:
    built: list[int] = []
    c = HieroChain("mainnet", ACCT, "https://mirror.invalid", "0.0.456858", "0.0.10942279", Usd(4.0),
                   AllowlistSigner(Secrets(role="agent"), {}, Usd(4.0), account_id=ACCT), 5.0, transport=httpx.MockTransport(Mirror()),
                   client_factory=lambda: built.append(1))
    assert c.approve_usdc(Usd(5.0)).status == "FAILED"
    assert c.approve_usdc(Usd(3.0)).status == "FAILED"
    assert built == []


def test_cancel_authorization_params() -> None:
    p = cancel_authorization_params(IntentId("01a21f85-7676-7505-957a-962e3c1ac61c"))
    assert p[:4].hex() == "40526e47" and len(p) == 36
    assert int.from_bytes(p[4:], "big") == 0x01a21f8576767505957a962e3c1ac61c


# --- AccountNormalizer (R99) ----------------------------------------------------------------

SEED = "0.0.10942344"
SEED_EVM = "0x" + "ab" * 20


def _normalizer(calls: list[str]) -> AccountNormalizer:
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path == f"/api/v1/accounts/{SEED_EVM}":
            return httpx.Response(200, json={"account": SEED, "evm_address": SEED_EVM})
        return httpx.Response(404, json={})

    return AccountNormalizer("https://mirror.invalid", 5.0, transport=httpx.MockTransport(handler))


def test_normalizer_maps_evm_and_caches(no_network: None) -> None:
    calls: list[str] = []
    n = _normalizer(calls)
    assert n.to_account_id(SEED) == SEED and calls == []
    assert n.to_account_id(SEED_EVM) == SEED
    assert n.to_account_id(SEED_EVM.upper().replace("0X", "0x")) == SEED
    assert len(calls) == 1  # cached
    assert n.to_account_id("0x" + "0" * 24 + f"{10942344:016x}") == SEED  # long-zero: no lookup
    assert len(calls) == 1


def test_normalizer_unknown_or_offline_leaves_owner(no_network: None) -> None:
    calls: list[str] = []
    n = _normalizer(calls)
    other = "0x" + "cd" * 20
    assert n.to_account_id(other) == other
    assert n.to_account_id(other) == other and len(calls) == 2  # a failure is not cached
    offline = AccountNormalizer("https://mirror.invalid", 1.0)  # real transport, network blocked
    assert offline.to_account_id(SEED_EVM) == SEED_EVM


def test_policy_hash_file_only(no_network: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """R99: the Policy hash comes from the file; a normalizer (stubbed or offline) changes nothing."""
    from conftest import PAPER_POLICY

    from mercatrix.policy import load_policy

    p1, h1 = load_policy(str(PAPER_POLICY))
    monkeypatch.setattr(AccountNormalizer, "to_account_id", lambda self, o: "0.0.999")
    p2, h2 = load_policy(str(PAPER_POLICY))
    assert h1 == h2 == policy_hash(PAPER_POLICY.read_text())
    assert p1.seed_accounts == p2.seed_accounts == (SEED,)
    assert isinstance(p1, Policy)


def test_endpoints_in_one_place() -> None:
    """The Prism, mirror-node, Hashio and HashScan hosts appear only in venue/endpoints.py (lane 1). The lane 2
    Chainlink feed keeps its own Hashio line (feeds/chainlink.py, ticket 7 owns it)."""
    hosts = re.compile(r"prism\.market|mirrornode\.hedera\.com|hashio\.io|hashscan\.io")
    src = REPO_ROOT / "src" / "mercatrix"
    found = sorted(p.relative_to(src).as_posix() for p in src.rglob("*.py") if hosts.search(p.read_text()))
    assert found == ["feeds/chainlink.py", "venue/endpoints.py"]
