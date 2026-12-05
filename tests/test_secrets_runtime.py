"""R83 secrets and R110 runtime config: env vars only, names in errors, never values."""

from __future__ import annotations

import httpx
import pytest
from conftest import LIVE_POLICY, PAPER_POLICY

from mercatrix import runtime as runtime_mod
from mercatrix import secrets as secrets_mod
from mercatrix.runtime import ConfigMissing, load_runtime
from mercatrix.secrets import Secrets, SecretsMissing, load_secrets

SECRET_VARS = ("HEDERA_OPERATOR_KEY", "ANTHROPIC_API_KEY", "STOP_SECRET", "PRISM_JWT")
RUNTIME_VARS = ("POLICY_PATH", "STORE_PATH", "JSONL_PATH", "HEDERA_NETWORK", "HEDERA_ACCOUNT_ID", "EVM_ADDRESS",
                "HCS_TOPIC_ID", "MIRROR_BASE_URL", "CORS_ORIGIN")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for v in SECRET_VARS + RUNTIME_VARS:
        monkeypatch.delenv(v, raising=False)


def test_missing_secret_stops(monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    seen: list[httpx.Request] = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)))

    def start_live_agent() -> None:
        s = load_secrets("agent", "LIVE")
        client.get("https://prism.invalid/markets", headers={"x": s.role})

    with pytest.raises(SecretsMissing) as ei:
        start_live_agent()
    assert seen == []
    assert "HEDERA_OPERATOR_KEY" in str(ei.value) and "ANTHROPIC_API_KEY" in str(ei.value)

    # one present, one missing: names only the missing one, never the present value
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", "302e-secret-key-value")
    with pytest.raises(SecretsMissing) as ei:
        load_secrets("agent", "LIVE")
    assert "ANTHROPIC_API_KEY" in str(ei.value)
    assert "HEDERA_OPERATOR_KEY" not in str(ei.value)
    assert "302e-secret-key-value" not in str(ei.value)
    # empty counts as missing
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    with pytest.raises(SecretsMissing, match="ANTHROPIC_API_KEY"):
        load_secrets("agent", "LIVE")
    # LIVE web needs the key and the stop secret; LIVE kit needs the operator key
    monkeypatch.delenv("HEDERA_OPERATOR_KEY")
    with pytest.raises(SecretsMissing, match="STOP_SECRET"):
        load_secrets("web", "LIVE")
    with pytest.raises(SecretsMissing, match="HEDERA_OPERATOR_KEY"):
        load_secrets("kit", "LIVE")


def test_live_secrets_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEDERA_OPERATOR_KEY", "k-op")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k-llm")
    monkeypatch.setenv("STOP_SECRET", "k-stop")
    a = load_secrets("agent", "LIVE")
    assert (a.hedera_operator_key, a.anthropic_api_key, a.stop_secret) == ("k-op", "k-llm", None)
    w = load_secrets("web", "LIVE")
    assert (w.hedera_operator_key, w.anthropic_api_key, w.stop_secret) == (None, "k-llm", "k-stop")
    k = load_secrets("kit", "LIVE")
    assert (k.hedera_operator_key, k.anthropic_api_key, k.stop_secret) == ("k-op", None, None)


def test_secrets_repr_hides_values() -> None:
    s = Secrets(role="web", hedera_operator_key="v-op-123", anthropic_api_key="v-llm-456", stop_secret="v-stop-789")
    for text in (repr(s), str(s), f"{s}", f"{s!r}"):
        for v in ("v-op-123", "v-llm-456", "v-stop-789"):
            assert v not in text
    assert "web" in repr(s)


def test_paper_needs_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for role in ("agent", "web", "kit"):
        s = load_secrets(role, "PAPER")  # type: ignore[arg-type]
        assert (s.hedera_operator_key, s.anthropic_api_key, s.stop_secret) == (None, None, None)
    # present values are used in PAPER
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k-llm")
    monkeypatch.setenv("STOP_SECRET", "k-stop")
    assert load_secrets("agent", "PAPER").anthropic_api_key == "k-llm"
    assert load_secrets("web", "PAPER").stop_secret == "k-stop"
    assert load_secrets("agent", "PAPER").stop_secret is None  # the agent never reads STOP_SECRET


def test_no_dotenv_and_no_prism_jwt() -> None:
    src = (secrets_mod.__file__, runtime_mod.__file__)
    for path in src:
        with open(path) as fh:
            text = fh.read()
        assert "dotenv" not in text and ".env\"" not in text
        assert "PRISM_JWT" not in text


def _set(monkeypatch: pytest.MonkeyPatch, policy: str, **extra: str) -> None:
    base = {
        "POLICY_PATH": policy, "STORE_PATH": "/data/s.db", "JSONL_PATH": "/data/r.jsonl",
        "HEDERA_NETWORK": "mainnet", "HEDERA_ACCOUNT_ID": "0.0.10", "EVM_ADDRESS": "0xabc",
        "MIRROR_BASE_URL": "https://mirror.example", **extra,
    }
    for k, v in base.items():
        monkeypatch.setenv(k, v)


def test_runtime_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # missing POLICY_PATH: named
    with pytest.raises(ConfigMissing, match="POLICY_PATH"):
        load_runtime("agent")
    # PAPER agent: no HCS_TOPIC_ID needed; mode comes from the Policy file
    _set(monkeypatch, str(PAPER_POLICY))
    rt = load_runtime("agent")
    assert rt.mode == "PAPER" and rt.role == "agent"
    assert (rt.policy_path, rt.store_path, rt.jsonl_path) == (str(PAPER_POLICY), "/data/s.db", "/data/r.jsonl")
    assert (rt.hedera_network, rt.account_id, rt.evm_address) == ("mainnet", "0.0.10", "0xabc")
    assert (rt.hcs_topic_id, rt.mirror_base_url, rt.cors_origin) == (None, "https://mirror.example", None)
    # LIVE agent: HCS_TOPIC_ID required, named
    monkeypatch.setenv("POLICY_PATH", str(LIVE_POLICY))
    with pytest.raises(ConfigMissing, match="HCS_TOPIC_ID"):
        load_runtime("agent")
    monkeypatch.setenv("HCS_TOPIC_ID", "0.0.777")
    live = load_runtime("agent")
    assert (live.mode, live.hcs_topic_id) == ("LIVE", "0.0.777")
    # each missing agent var is named
    for var in ("STORE_PATH", "JSONL_PATH", "HEDERA_NETWORK", "HEDERA_ACCOUNT_ID", "EVM_ADDRESS", "MIRROR_BASE_URL"):
        old = runtime_mod.os.environ.pop(var)
        with pytest.raises(ConfigMissing, match=var):
            load_runtime("agent")
        monkeypatch.setenv(var, old)
    # web needs CORS_ORIGIN and no account ids
    monkeypatch.delenv("HEDERA_ACCOUNT_ID")
    monkeypatch.delenv("EVM_ADDRESS")
    with pytest.raises(ConfigMissing, match="CORS_ORIGIN"):
        load_runtime("web")
    monkeypatch.setenv("CORS_ORIGIN", "https://mercatrix.vercel.app")
    web = load_runtime("web")
    assert (web.cors_origin, web.account_id, web.evm_address) == ("https://mercatrix.vercel.app", None, None)
    # kit needs the account ids
    with pytest.raises(ConfigMissing, match="HEDERA_ACCOUNT_ID"):
        load_runtime("kit")
    # a bad network value is named, not echoed
    monkeypatch.setenv("HEDERA_NETWORK", "devnet-zz")
    with pytest.raises(ConfigMissing, match="HEDERA_NETWORK") as ei:
        load_runtime("web")
    assert "devnet-zz" not in str(ei.value)


def test_runtime_missing_policy_file(monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, "/nonexistent/policy.paper.toml")
    with pytest.raises(ConfigMissing, match="POLICY_PATH"):
        load_runtime("agent")
