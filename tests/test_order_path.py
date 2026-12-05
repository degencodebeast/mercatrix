"""R8 (no order or signing path in the lane 2 modules) and R99 at tick level (a Seed owner in EVM form reaches
decide() in the Policy's 0.0.x form)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from conftest import REPO_ROOT
from test_tick import NOW, _build
from venue_fakes import SEED, clients, order
from walking_feeds import use_recorded_feeds

from mercatrix.domain import Decision, MarketView
from mercatrix.policy import Policy
from mercatrix.venue.accounts import AccountNormalizer
from mercatrix.venue.book import BookTracker
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_read import MarketCache, PrismReadHttp, StubPrismRead
from mercatrix.walking_path import WALKING_MARKET

LANE2 = ["mercatrix.identity.check", "mercatrix.identity.rules", "mercatrix.strategy", "mercatrix.pricer",
         "mercatrix.feeds.hub", "mercatrix.review", "mercatrix.llm", "mercatrix.trypanel", "mercatrix.web"]


def test_no_order_path() -> None:
    """R8: a fresh interpreter imports the lane 2 modules; no order client, signer, chain or hiero is loaded."""
    code = (
        "import sys\n"
        + "".join(f"import {m}\n" for m in LANE2)
        + "bad = sorted(m for m in sys.modules if m.endswith('prism_orders') or m in "
        "('mercatrix.venue.signer', 'mercatrix.venue.chain') or m.split('.')[0] == 'hiero_sdk_python')\n"
        "print(','.join(bad))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=REPO_ROOT, env={"PYTHONPATH": str(REPO_ROOT / "src"), "PATH": ""}, check=True)
    assert out.stdout.strip() == ""


SEED_EVM = "0x" + "5e" * 20


class Capture:
    def __init__(self) -> None:
        self.views: list[MarketView] = []

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        self.views.append(v)
        return []


def test_seed_owner_evm_form(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R99: a book owner in EVM form reaches decide() as 0.0.10942344, the Policy's Seed entry, so venue_seed can
    match. The Hold `venue_seed` itself is decide()'s rule (R64, ticket 9); this test stops at the MarketView."""
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    fake = FakePrism(upstream=StubPrismRead())
    fake.seed(WALKING_MARKET, [order("01a21f85-7676-7505-957a-962e3c1ac61c", "BUY_YES", 520_000, owner=SEED_EVM)])

    def mirror(req: httpx.Request) -> httpx.Response:
        ok = req.url.path == f"/api/v1/accounts/{SEED_EVM}"
        return httpx.Response(200, json={"account": SEED}) if ok else httpx.Response(404)

    norm = AccountNormalizer("https://mirror.invalid", 5.0, transport=httpx.MockTransport(mirror))
    read, _ = clients(fake)
    ag.read = MarketCache(PrismReadHttp(read._http, owner_of=norm.to_account_id), ag.policy.metadata_refresh)  # type: ignore[assignment]
    ag.tracker = BookTracker(start=NOW)
    cap = Capture()
    ag.strategy = cap
    ag.tick(NOW)
    (v,) = cap.views
    assert [o.owner for o, _ in v.foreign] == [SEED]
    assert v.foreign[0][0].owner in v.seed_accounts and SEED in ag.policy.seed_accounts
