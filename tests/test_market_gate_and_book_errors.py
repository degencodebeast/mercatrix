"""Q-06e-1 A and B: a closed or closing market is never polled; a single-market book read error never crashes
the tick (R114): that market Holds `book_unavailable` and the other markets keep quoting."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from test_tick import NOW, Proceed, QuoteStrategy, _build, _records
from walking_feeds import use_recorded_feeds

from mercatrix import review as review_mod
from mercatrix import venue as venue_mod
from mercatrix.domain import MarketId, Usd
from mercatrix.venue import prism_wire as w
from mercatrix.venue.fake import FakePrism
from mercatrix.venue.prism_read import StubPrismRead
from mercatrix.walking_path import WALKING_MARKET, WALKING_PRISM_MARKET

BAD = MarketId("01a1d6c7-9072-749a-8d5b-425b676208c2")
EXPIRED = MarketId("01a1d6c5-0000-7000-8000-000000000001")


def _live(bad_mode: str | None, extra_closes: dict[MarketId, timedelta]) -> tuple[httpx.MockTransport, list[str]]:
    """A live Prism stand-in: the walking market plus extra markets (closing `delta` after NOW). `bad_mode` makes
    GetBook of BAD answer `not_found` (grpc-status 5) or `http500`."""
    fake = FakePrism(upstream=StubPrismRead())
    for mid, delta in extra_closes.items():
        fake.markets.append(dataclasses.replace(WALKING_PRISM_MARKET, market=mid, closes_at=NOW + delta))
    polled: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == w.GET_BOOK:
            data, _ = w.unframe(req.content)
            market, _ = w.decode_book_request(data[0])
            polled.append(market)
            if market == BAD and bad_mode == "not_found":
                return httpx.Response(200, content=w.grpc_body(b"", 5, "Market%20not%20found"),
                                      headers={"content-type": "application/grpc-web+proto"})
            if market == BAD and bad_mode == "http500":
                return httpx.Response(500)
        return fake(req)

    return httpx.MockTransport(handler), polled


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport):  # type: ignore[no-untyped-def]
    use_recorded_feeds(monkeypatch)
    monkeypatch.setattr(venue_mod, "PAPER_READ_TRANSPORT", lambda: transport)
    ag = _build(tmp_path)
    ag.strategy = QuoteStrategy()  # the REAL RiskGate stays (Q-06e-2)
    ag.policy = ag.risk.policy = dataclasses.replace(ag.policy, capital_cap_usd=Usd(100.0))  # not under test here
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    return ag


@pytest.mark.parametrize(("delta_s", "kept"), [(-86400.0, False), (0.0, False), (10.0, False), (11.0, True)])
def test_expired_market_never_polled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delta_s: float, kept: bool,
                                     no_network: None) -> None:
    """A: a market whose closes_at is not later than now + tick_s (10 s) is dropped: no book read, no Decision."""
    t, polled = _live(None, {EXPIRED: timedelta(seconds=delta_s)})
    ag = _agent(tmp_path, monkeypatch, t)
    ag.startup()
    polled.clear()
    ag.tick(NOW)
    assert WALKING_MARKET in polled
    assert (EXPIRED in polled) is kept
    seen = {r.get("m") for r in _records(tmp_path)}
    assert (EXPIRED in seen) is kept


@pytest.mark.parametrize("mode", ["not_found", "http500"])
def test_bad_book_holds_and_does_not_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str,
                                           no_network: None) -> None:
    """B, 3 ticks with one bad market: no crash, the bad market Holds `book_unavailable`, the good one quotes."""
    t, _ = _live(mode, {BAD: timedelta(days=10)})
    ag = _agent(tmp_path, monkeypatch, t)
    ag.startup()
    for i in range(3):
        ag.tick(NOW + timedelta(seconds=i * ag.policy.tick_s))
    recs = _records(tmp_path)
    bad = [r for r in recs if r.get("m") == BAD]
    good = [r for r in recs if r.get("m") == WALKING_MARKET and r["k"] in ("quote", "reprice")]
    # the real gate turns the Hold into its stale Pull at entry (Q-06e-2), then Holds while it stays bad
    assert bad and {(r["k"], r["code"]) for r in bad} <= {("pull", "stale_reference"), ("hold", "still_stale"),
                                                          ("hold", "book_unavailable")}
    assert len(good) >= 1  # the other market keeps quoting
    assert [e.data["trading_state"] for e in ag.store.events("status")] == ["ACTIVE"] * 3  # no HALT
    rows = [{m["market"]: m for m in e.data["markets"]} for e in ag.store.events("status")]
    assert next(r[BAD]["last_code"] for r in rows) in ("stale_reference", "still_stale", "book_unavailable")


def test_bad_book_pulls_live_orders_then_resumes_through_the_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                  no_network: None) -> None:
    """Q-06e-2 through the tick: BAD quotes while healthy; its book then fails for 2 ticks (one Pull cancels its
    live orders, one stale episode); 3 good ticks later it quotes again. The other market quotes throughout."""
    mode: dict[str, str | None] = {"v": None}
    fake = FakePrism(upstream=StubPrismRead())
    fake.markets.append(dataclasses.replace(WALKING_PRISM_MARKET, market=BAD, closes_at=NOW + timedelta(days=10)))

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == w.GET_BOOK:
            data, _ = w.unframe(req.content)
            market, _ = w.decode_book_request(data[0])
            if market == BAD and mode["v"] == "not_found":
                return httpx.Response(200, content=w.grpc_body(b"", 5, "Market%20not%20found"),
                                      headers={"content-type": "application/grpc-web+proto"})
        return fake(req)

    ag = _agent(tmp_path, monkeypatch, httpx.MockTransport(handler))
    ag.startup()
    step = timedelta(seconds=ag.policy.tick_s)
    plan = [None, None, "not_found", "not_found", None, None, None, None, None]
    for i, m in enumerate(plan):
        mode["v"] = m
        ag.tick(NOW + i * step)
    bad = [(r["k"], r["code"]) for r in _records(tmp_path) if r.get("m") == BAD]
    assert ("quote", "quote_ok") in bad[:2] or bad[0][0] in ("quote", "reprice")  # healthy ticks quote
    assert ("pull", "stale_reference") in bad  # one Pull at entry; it cancels the market's live orders
    assert sum(1 for k in bad if k == ("pull", "stale_reference")) <= 2  # a second only while an order is open
    assert ("hold", "stale_resume_wait") in bad  # fresh again: wait out stale_resume_ticks
    assert bad[-1][0] in ("quote", "reprice")  # resumed
    assert len([e for e in ag.store.events("stale_episode") if e.data["market"] == BAD]) == 1
    walking = [r for r in _records(tmp_path) if r.get("m") == WALKING_MARKET and r["k"] in ("quote", "reprice")]
    assert len(walking) >= 3  # the other market never stopped
    open_bad = [o for o in ag.ledger.view().orders if o.market == BAD and o.state.name in ("OPEN", "PARTIAL")]
    assert len(open_bad) >= 1  # quoting again at the end
