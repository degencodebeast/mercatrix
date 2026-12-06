"""Ticket 27: the Python why port gives the same sentence as the board's JS for the shared fixture."""

from __future__ import annotations

import json

import pytest
from conftest import REPO_ROOT

from mercatrix.whytext import cents, why_sentence

CASES = json.loads((REPO_ROOT / "tests" / "fixtures" / "why_cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_why_matches_js_fixture(case: dict[str, object]) -> None:
    assert why_sentence(case["rec"], case["title"], case["prev"]) == case["sentence"]  # type: ignore[arg-type]


def test_cents_rounds_like_js_to_fixed() -> None:
    assert cents(0.25) == "0.3c"  # JS toFixed(1) takes the larger on an exact tie
    assert cents(30.0) == "30c"
    assert cents(None) == "none"
