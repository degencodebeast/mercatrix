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


def test_every_reason_code_is_pinned_by_the_fixture() -> None:
    """Each code in the Python table has a fixture case (so the JS table pins it) and the gap suffix is pinned."""
    from mercatrix.whytext import reason_table

    pinned = {c["rec"].get("code") for c in CASES}
    assert set(reason_table()) <= pinned
    gapped = {c["rec"]["code"] for c in CASES if "sxg" in c["rec"] and "Size times gap: USD" in c["sentence"]}
    assert {"venue_seed", "take_path_off", "check_mapping"} <= gapped
