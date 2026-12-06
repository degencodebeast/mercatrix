"""`.env.example` lists every variable the compose file reads, keeps secrets empty, and `.env` stays out of Git."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ("HEDERA_OPERATOR_KEY", "ANTHROPIC_API_KEY", "STOP_SECRET")


def _example() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (ROOT / ".env.example").read_text().splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=([^#]*)", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def test_every_compose_variable_is_listed() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    names = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", compose))
    assert names, "the compose file reads no variable?"
    assert names <= set(_example()), sorted(names - set(_example()))


def test_secrets_are_empty_and_values_look_like_placeholders() -> None:
    ex = _example()
    for name in SECRETS:
        assert ex[name] == "", f"{name} must be empty in the example"
    for name, value in ex.items():
        assert not re.search(r"sk-[A-Za-z0-9_-]{10,}|[0-9a-fA-F]{64}|eyJ[A-Za-z0-9_-]{10,}", value), name


def test_gitignore_keeps_the_real_env_out_and_the_example_in() -> None:
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in lines and "!.env.example" in lines
