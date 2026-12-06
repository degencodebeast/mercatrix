"""R84, R85, R93: compose, Dockerfile additions and Coolify config as files (text checks; no Docker needed)."""

from __future__ import annotations

import re

from conftest import REPO_ROOT

COMPOSE = (REPO_ROOT / "docker-compose.yml").read_text()


COMMON = re.search(r"^x-common: &common\n((?:  .*\n)+)", COMPOSE, re.MULTILINE).group(0)  # type: ignore[union-attr]


def _service(name: str) -> str:
    m = re.search(rf"^  {name}:\n((?:    .*\n|\n)+)", COMPOSE, re.MULTILINE)
    assert m, name
    assert "<<: *common" in m.group(1)  # shared settings (UID, volume, hardening) come from x-common
    return COMMON + m.group(1)


def test_two_services_same_image_same_uid_same_volume() -> None:
    agent, web = _service("agent"), _service("web")
    for s in (agent, web):
        assert re.search(r'user: "10001:10001"', s)  # the non-root UID that owns /data in the image
        assert "mercatrix-data:/data" in s
        assert re.search(r"mem_limit: \d+m", s) and re.search(r"cpus: ", s)  # R84 limits
        assert "read_only: true" in s and "no-new-privileges" in s
        assert re.search(r"cap_drop:\n\s+- ALL", s)
    assert 'command: ["python", "-m", "mercatrix.web"]' in web
    assert "mercatrix.web" not in agent


def test_stop_grace_period_and_healthcheck() -> None:
    assert "stop_grace_period: 90s" in _service("agent")  # R85: longer than the cancel-all timeout (R114)
    web = _service("web")
    assert "/status" in web and "healthcheck:" in web


def test_no_host_port_in_base_compose() -> None:
    """R85: no host port in the deployed file; the Coolify proxy reaches web on the internal port."""
    assert not re.search(r"^\s+ports:", COMPOSE, re.MULTILINE)
    assert re.search(r'expose:\n\s+- "8000"', _service("web"))


def test_secrets_by_name_and_split_by_role() -> None:
    agent, web = _service("agent"), _service("web")
    assert "HEDERA_OPERATOR_KEY" in agent and "HEDERA_OPERATOR_KEY" not in web  # R8, R83: web holds no key
    assert "STOP_SECRET" in web and "STOP_SECRET" not in agent
    for s in (agent, web):
        assert not re.search(r"(KEY|SECRET|JWT)\w*:\s*['\"]?[A-Za-z0-9+/=]{16,}", s)  # no literal value


def test_policy_path_chooses_mode_and_forwarded_ips_required() -> None:
    """R85, R110: LIVE = POLICY_PATH set to policy.live.toml, no rebuild. Gate 11: FORWARDED_ALLOW_IPS is set."""
    assert re.search(r"POLICY_PATH: \$\{POLICY_PATH:-/app/policy/policy\.paper\.toml\}", COMPOSE)
    assert re.search(r"FORWARDED_ALLOW_IPS: \$\{FORWARDED_ALLOW_IPS:\?", _service("web"))


def test_local_override_publishes_loopback_only() -> None:
    local = (REPO_ROOT / "compose.local.yml").read_text()
    assert re.search(r'- "127\.0\.0\.1:\d+:8000"', local)
    assert "0.0.0.0:" not in local


def test_dockerfile_installs_kit_wrapper_on_path() -> None:
    text = (REPO_ROOT / "Dockerfile").read_text()
    assert re.search(r"^COPY kit /usr/local/bin/kit$", text, re.MULTILINE)
    assert (REPO_ROOT / "kit").read_text().splitlines()[-1] == 'exec python -m mercatrix.kit "$@"'


def test_smoke_script_and_coolify_notes_exist() -> None:
    assert (REPO_ROOT / "scripts" / "paper_smoke.py").is_file()
    notes = (REPO_ROOT / "deploy" / "COOLIFY.md").read_text()
    for needle in ("POLICY_PATH", "policy.live.toml", "FORWARDED_ALLOW_IPS", "HTTPS", "stop_grace_period"):
        assert needle in notes, needle


def test_smoke_script_counts_status_ticks_not_decisions() -> None:
    """Gate 06 F4: PAPER logs only `config` until ticket 4a, so the smoke counts distinct /status times."""
    text = (REPO_ROOT / "scripts" / "paper_smoke.py").read_text()
    assert "decision records" not in text and "/status" in text and "ticks" in text


def test_operator_key_marked_live_only() -> None:
    assert "LIVE only" in COMPOSE and "LIVE only" in (REPO_ROOT / "deploy" / "COOLIFY.md").read_text()


def test_agent_passes_ens_name_with_empty_default() -> None:
    assert re.search(r"ENS_NAME:\s*\$\{ENS_NAME:-\}", _service("agent"))  # optional: PAPER and LIVE start without it
    assert "ENS_NAME" not in _service("web")  # chain role only (runtime.py)


def test_store_and_jsonl_paths_come_from_env_with_todays_defaults() -> None:
    """Ticket 33: both services read STORE_PATH and JSONL_PATH from the environment (a fresh log for a new run needs
    no file edit); with no variable set the values are the ones the file held before."""
    forms = {"STORE_PATH": "${STORE_PATH:-/data/store.db}", "JSONL_PATH": "${JSONL_PATH:-/data/records.jsonl}"}
    for name in ("agent", "web"):
        s = _service(name)
        for key, form in forms.items():
            assert re.findall(rf"^\s+{key}: (.+)$", s, re.MULTILINE) == [form], (name, key)
    for key, form in forms.items():
        assert COMPOSE.count(f"{key}: {form}") == 2  # exactly the two services, no other path line
        default = re.fullmatch(r"\$\{(\w+):-(.+)\}", form)
        assert default is not None and default.group(1) == key
    # no variable set: the defaults equal the former hard-coded values
    assert re.findall(r"^\s+(?:STORE|JSONL)_PATH: .*:-(.+)\}$", COMPOSE, re.MULTILINE) == (
        ["/data/store.db", "/data/records.jsonl"] * 2)
