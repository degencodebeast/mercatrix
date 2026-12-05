"""R94 freeze gate: at code freeze no module above the cut line has STUB = True."""

from __future__ import annotations

import importlib
import pkgutil
from datetime import UTC, datetime

import pytest

import mercatrix

# Code freeze: Sun 2026-12-06 03:00 Lagos (UTC+1).
FREEZE_AT = datetime(2026, 12, 6, 2, 0, 0, tzinfo=UTC)
# Modules below the cut line keep their safe stub and are listed in the README under "Not in this release".
# Today the cut line removes parts of modules (Take live path, Kalshi feed), not whole modules: none here.
BELOW_CUT: frozenset[str] = frozenset()


def stubs_above_cut() -> list[str]:
    names = [m.name for m in pkgutil.walk_packages(mercatrix.__path__, "mercatrix.")] + ["mercatrix"]
    return sorted(n for n in names if getattr(importlib.import_module(n), "STUB", False) and n not in BELOW_CUT)


def test_no_stubs_above_cut() -> None:
    left = stubs_above_cut()
    if datetime.now(UTC) < FREEZE_AT:
        pytest.skip(f"before code freeze; {len(left)} stub modules left: {', '.join(left)}")
    assert left == []


def test_stub_list_sees_agent_real() -> None:
    """The gate's own check: a real module (agent, 1b) is not listed; every listed module is a stub."""
    left = stubs_above_cut()
    assert "mercatrix.agent" not in left
    assert all(importlib.import_module(n).STUB is True for n in left)
