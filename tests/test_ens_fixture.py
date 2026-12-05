"""R136: the shared fixture the JS verifier also reads (dashboard/tests/ens_verify.test.mjs): both must give the
same checks, details included, on a match and on each mismatch."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mercatrix import ens

FIX = json.loads((Path(__file__).parent.parent / "dashboard/tests/fixtures/ens_verify.json").read_text())


class _Reader:
    def __init__(self, records: dict[str, Any]) -> None:
        self.r = records

    def text(self, name: str, key: str) -> str | None:
        return self.r["text"].get(key)

    def data(self, name: str, key: str) -> bytes | None:
        v = self.r["data"].get(key)
        return None if v is None else bytes.fromhex(v)


@pytest.mark.parametrize("case", FIX["cases"], ids=lambda c: c["name"])
def test_python_verifier_matches_the_shared_fixture(case: dict[str, Any]) -> None:
    checks = ens.verify_agent(_Reader(case["records"]), FIX["name"], **case["params"])
    assert [c.ok for c in checks] == case["expected"]
    assert [c.detail for c in checks] == case["expected_detail"]
