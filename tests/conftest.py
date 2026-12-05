"""Shared test setup. Hypothesis profiles (workflow L60): chosen by HYPOTHESIS_PROFILE."""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from hypothesis import settings

settings.register_profile("default", max_examples=200, deadline=timedelta(milliseconds=500))
settings.register_profile("deep", max_examples=2000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

# Stateful tests (RuleBasedStateMachine) take their step count from here.
STATEFUL_STEP_COUNT = {"default": 50, "deep": 200}[os.environ.get("HYPOTHESIS_PROFILE", "default")]

REPO_ROOT = Path(__file__).resolve().parent.parent
PAPER_POLICY = REPO_ROOT / "policy" / "policy.paper.toml"
LIVE_POLICY = REPO_ROOT / "policy" / "policy.live.toml"


class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Any socket creation or DNS lookup raises."""

    def refuse(*_a: object, **_k: object) -> None:
        raise NetworkBlocked("network blocked in this test")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    yield
