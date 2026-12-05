"""make_feeds wires the real feeds; every call goes through the injected transport (no network)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds.chainlink import DECIMALS_SELECTOR
from mercatrix.feeds.hub import make_feeds
from mercatrix.feeds.keys import dated_key
from mercatrix.policy import Policy
from mercatrix.walking_path import WALKING_REF_KEY

FX = Path(__file__).parent / "fixtures" / "feeds"


def word(n: int) -> str:
    return n.to_bytes(32, "big").hex()


def gamma_reply(request: httpx.Request) -> httpx.Response:
    """Gamma `GET /markets?slug=`: like the live API, a closed market is listed only with closed=true."""
    name = "gamma_market_btc_dip_60k.json" if "dip" in request.url.params["slug"] else "gamma_market_fed_no_change.json"
    rows = json.loads((FX / name).read_text())
    want_closed = request.url.params.get("closed") == "true"
    return httpx.Response(200, json=[r for r in rows if bool(r.get("closed")) == want_closed])


def router(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host == "www.deribit.com":
        return httpx.Response(200, json=json.loads((FX / "deribit_book_summary_btc.json").read_text()))
    if host == "mainnet.hashio.io":
        body = json.loads(request.content)
        if body["params"][0]["data"] == DECIMALS_SELECTOR:
            result = "0x" + word(8)
        else:
            ts = int(datetime.now(UTC).timestamp())
            result = "0x" + "".join(word(x) for x in (1, 18_500_000, ts, ts, 1))
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})
    if host == "api.saucerswap.finance":
        return httpx.Response(200, json=json.loads((FX / "saucerswap_sauce_latest.json").read_text()))
    if host == "gamma-api.polymarket.com":
        return gamma_reply(request)
    if host == "clob.polymarket.com":
        return httpx.Response(200, json=json.loads((FX / "clob_book_fed_yes.json").read_text()))
    if host == "api.elections.kalshi.com":  # recorded Kalshi replies (ticket 7k)
        name = "markets_KXFEDDECISION-26DEC.json" if request.url.path.endswith("/markets") else "orderbook_KXFEDDECISION-26DEC-H0.json"
        return httpx.Response(200, json=json.loads((FX.parent / "kalshi" / name).read_text()))
    raise AssertionError(f"unexpected host {host}")


def test_make_feeds_polls_deribit_and_hbar_model(no_network: None) -> None:
    hub = make_feeds(Policy(mode="PAPER"), None, transport=httpx.MockTransport(router))  # type: ignore[arg-type]
    venues = {m.venue for m in hub.markets()}
    assert {"deribit", "price_model:HBAR", "price_model:SAUCE", "polymarket"} <= venues
    hbar = RefRequest(dated_key(RefKey("price_model:HBAR", "HBAR-USD", "0.25"), datetime(2027, 1, 1, tzinfo=UTC)), datetime(2027, 1, 1, tzinfo=UTC), 0.25)
    deribit = RefRequest(WALKING_REF_KEY, datetime(2026, 12, 16, 18, tzinfo=UTC), 60000.0)
    hub.poll([hbar, deribit])
    for req in (hbar, deribit):
        q = hub.latest(req.key)
        assert q is not None and 0.0 <= q.yes_prob <= 1.0 and q.ts_source == "venue"
        assert not hub.is_stale(req.key, q.read_at, Policy(mode="PAPER"))
