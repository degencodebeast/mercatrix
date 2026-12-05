"""Ticket 07f: bad replies mean stale (R30, R52), total call deadline (R52), per-strike model key (R1)."""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest

from mercatrix.domain import RefKey, RefRequest
from mercatrix.feeds._http import request_json
from mercatrix.feeds.chainlink import DECIMALS_SELECTOR, ChainlinkSpot
from mercatrix.feeds.deribit import DeribitFeed
from mercatrix.feeds.hub import FeedError, FeedHub
from mercatrix.feeds.keys import dated_key, strike_text
from mercatrix.feeds.model import EwmaVol
from mercatrix.feeds.price_model import PriceModelFeed
from mercatrix.feeds.saucerswap import SaucerSwapSpot
from mercatrix.policy import Policy

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
TARGET = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
P = Policy(mode="PAPER")


def _client(handler) -> httpx.Client:  # type: ignore[no-untyped-def]
    return httpx.Client(transport=httpx.MockTransport(handler))


def _hashio_bad(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": "0x" + "zz" * 32})


def _sauce_string_ts(request: httpx.Request) -> httpx.Response:
    rows = [{"closeUsd": 0.007, "timestampSeconds": 1796464740},
            {"closeUsd": 0.007, "timestampSeconds": "1796464800"}]
    return httpx.Response(200, json=rows)


def _deribit_row(**over: object) -> dict:
    row = {"instrument_name": "BTC-18DEC26-60000-C", "mark_iv": 50.0, "underlying_price": 90000.0,
           "creation_timestamp": 1796464740000, "open_interest": 10.0}
    row.update(over)
    return row


def _deribit_with(row: dict):  # type: ignore[no-untyped-def]
    return lambda request: httpx.Response(200, json={"result": [row]})


def _hub_hashio() -> tuple[FeedHub, RefRequest]:
    feed = PriceModelFeed("HBAR", ChainlinkSpot(_client(_hashio_bad), 5.0, clock=lambda: NOW), _vol())
    return FeedHub([feed]), RefRequest(dated_key(RefKey("price_model:HBAR", "HBAR-USD", strike_text(0.05)), TARGET), TARGET, 0.05)


def _hub_sauce() -> tuple[FeedHub, RefRequest]:
    feed = PriceModelFeed("SAUCE", SaucerSwapSpot(_client(_sauce_string_ts), 5.0, clock=lambda: NOW), _vol())
    return FeedHub([feed]), RefRequest(dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", strike_text(0.009)), TARGET), TARGET, 0.009)


def _hub_deribit_strike() -> tuple[FeedHub, RefRequest]:
    feed = DeribitFeed(_client(_deribit_with(_deribit_row())), 5.0, clock=lambda: NOW)
    key = RefKey("deribit", "BTC-18DEC26-60000-C", "sixty-thousand")
    return FeedHub([feed]), RefRequest(key, TARGET, None)


def _hub_deribit_overflow() -> tuple[FeedHub, RefRequest]:
    feed = DeribitFeed(_client(_deribit_with(_deribit_row(creation_timestamp=10**30))), 5.0, clock=lambda: NOW)
    key = RefKey("deribit", "BTC-18DEC26-60000-C", "60000")
    return FeedHub([feed]), RefRequest(key, TARGET, 60000.0)


@pytest.mark.parametrize("build", [_hub_hashio, _hub_sauce, _hub_deribit_strike, _hub_deribit_overflow])
def test_poll_turns_parse_errors_into_stale(build) -> None:  # type: ignore[no-untyped-def]
    hub, req = build()
    hub.poll([req])  # must not raise
    assert hub.latest(req.key) is None
    assert hub.is_stale(req.key, NOW, P)


def test_parse_error_keeps_original_cause() -> None:
    feed = ChainlinkSpot(_client(_hashio_bad), 5.0, clock=lambda: NOW)
    with pytest.raises(FeedError) as info:
        feed.read()
    assert isinstance(info.value.__cause__, ValueError)


class _Drip(httpx.SyncByteStream):
    """Sends one byte per step; each step moves the fake clock forward."""

    def __init__(self, clock: list[float], step_s: float, n: int) -> None:
        self._clock, self._step_s, self._n = clock, step_s, n
        self.sent = 0

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(self._n):
            self._clock[0] += self._step_s
            self.sent += 1
            yield b" "


def test_total_deadline_slow_drip() -> None:
    clock = [100.0]
    drip = _Drip(clock, step_s=3.0, n=1000)
    client = _client(lambda request: httpx.Response(200, stream=drip))
    with pytest.raises(FeedError, match="deadline"):
        request_json(client, "GET", "https://example.test/x", 8.0, clock=lambda: clock[0])
    assert drip.sent <= 4  # stops soon after 8 s of fake time; does not read all 1000 bytes


def test_fast_reply_within_deadline_still_parses() -> None:
    client = _client(lambda request: httpx.Response(200, json={"ok": 1}))
    assert request_json(client, "GET", "https://example.test/x", 8.0) == {"ok": 1}


def test_price_model_key_per_strike() -> None:
    clock = {"now": NOW}
    rows = [{"closeUsd": 0.007, "timestampSeconds": int(NOW.timestamp())}]
    feed = PriceModelFeed("SAUCE", SaucerSwapSpot(_client(lambda r: httpx.Response(200, json=rows)), 5.0,
                                                  clock=lambda: clock["now"]), _vol())
    hub = FeedHub([feed])
    k_a = dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", strike_text(0.006)), TARGET)
    k_b = dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", strike_text(0.009)), TARGET)
    req_a, req_b = RefRequest(k_a, TARGET, 0.006), RefRequest(k_b, TARGET, 0.009)
    hub.poll([req_a, req_b])
    qa, qb = hub.latest(k_a), hub.latest(k_b)
    assert qa is not None and qb is not None
    assert qa.key == k_a and qb.key == k_b
    assert qa.yes_prob != qb.yes_prob
    # A request whose key has no strike, or a different strike than req.strike, is refused.
    shared = dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", None), TARGET)
    with pytest.raises(FeedError):
        feed.quote(RefRequest(shared, TARGET, 0.009))
    with pytest.raises(FeedError):
        feed.quote(RefRequest(k_a, TARGET, 0.009))
    # Format of the strike text may differ; the value must match.
    assert feed.quote(RefRequest(dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", "0.0090"), TARGET), TARGET, 0.009))


# ---- R126: stale window per venue ----

def _hub_for(venue: str, ts_source: str = "venue"):  # type: ignore[no-untyped-def]
    """A hub with one fake feed on `venue`; the test sets feed.venue_ts and feed.now per poll."""
    from mercatrix.domain import Prob, RefQuote, Usd

    class Fake:
        def __init__(self) -> None:
            self.venue = venue
            self.venue_ts: datetime | None = NOW
            self.now = NOW
            self.fail = False

        def refresh(self) -> None:
            if self.fail:
                raise FeedError("down")

        def markets(self):  # type: ignore[no-untyped-def]
            return []

        def quote(self, req: RefRequest):  # type: ignore[no-untyped-def]
            return RefQuote(req.key, Prob(0.3), Usd(0.0), self.now, self.venue_ts, ts_source)  # type: ignore[arg-type]

    f = Fake()
    key = RefKey(venue, "M", "1")  # type: ignore[arg-type]
    return f, FeedHub([f]), RefRequest(key, TARGET, 1.0)


@pytest.mark.parametrize(("venue", "window"), [
    ("deribit", 120), ("polymarket", 120), ("price_model:SAUCE", 360), ("price_model:HBAR", 1200),
])
def test_stale_window_per_venue(venue: str, window: int) -> None:
    from datetime import timedelta
    f, hub, req = _hub_for(venue)
    hub.poll([req])  # venue time moves once, at NOW
    assert not hub.is_stale(req.key, NOW + timedelta(seconds=window - 1), P)
    assert not hub.is_stale(req.key, NOW + timedelta(seconds=window), P)  # strict: older than
    assert hub.is_stale(req.key, NOW + timedelta(seconds=window + 1), P)
    # Frozen venue time on a good read: stale once the window passes.
    f.now = NOW + timedelta(seconds=window - 1)
    hub.poll([req])
    assert not hub.is_stale(req.key, NOW + timedelta(seconds=window - 1), P)
    assert hub.is_stale(req.key, NOW + timedelta(seconds=window + 1), P)
    # A failed read is stale at once.
    f2, hub2, req2 = _hub_for(venue)
    hub2.poll([req2])
    f2.fail = True
    hub2.poll([req2])
    assert hub2.is_stale(req2.key, NOW + timedelta(seconds=1), P)


def test_stale_window_local_time_per_venue() -> None:
    from datetime import timedelta
    f, hub, req = _hub_for("price_model:HBAR", ts_source="local")
    f.venue_ts = None
    hub.poll([req])
    assert not hub.is_stale(req.key, NOW + timedelta(seconds=1200), P)
    assert hub.is_stale(req.key, NOW + timedelta(seconds=1201), P)


def test_price_model_uses_policy_ewma() -> None:
    from mercatrix.feeds.hub import make_feeds
    from mercatrix.runtime import RuntimeConfig  # noqa: F401
    p = Policy(mode="PAPER", ewma_sigma0=0.9, ewma_half_life_s=1800.0, ewma_floor=0.11)
    hub = make_feeds(p, None, transport=httpx.MockTransport(lambda r: httpx.Response(500)))  # type: ignore[arg-type]
    vols = [f.vol for f in hub._feeds if hasattr(f, "vol")]
    assert len(vols) == 2
    for v in vols:
        assert v.sigma == pytest.approx(0.9) and v._halflife_s == 1800.0 and v._floor == 0.11


def test_ewma_rejects_nonpositive_half_life() -> None:
    from mercatrix.feeds.model import EwmaVol
    with pytest.raises(ValueError):
        EwmaVol(sigma0=0.7, halflife_s=0.0, floor=0.05)


def test_deribit_no_non_feederror() -> None:
    # (a) instrument_name is a list: the row is ignored, refresh and poll do not raise.
    feed = DeribitFeed(_client(_deribit_with(_deribit_row(instrument_name=["x"]))), 5.0, clock=lambda: NOW)
    hub = FeedHub([feed])
    key = RefKey("deribit", "BTC-18DEC26-60000-C", "60000")
    req = RefRequest(key, TARGET, 60000.0)
    hub.poll([req])
    assert hub.is_stale(key, NOW, P)
    assert list(hub.markets()) == []
    # (b) creation_timestamp 10**20: OSError or OverflowError becomes FeedError, the hub marks it stale.
    feed = DeribitFeed(_client(_deribit_with(_deribit_row(creation_timestamp=10**20))), 5.0, clock=lambda: NOW)
    hub = FeedHub([feed])
    hub.poll([req])
    assert hub.latest(key) is None and hub.is_stale(key, NOW, P)
    # (c) strike "²" passes str.isdigit() but int() fails: markets() must not raise.
    name = "BTC-18DEC26-²-C"
    feed = DeribitFeed(_client(_deribit_with(_deribit_row(instrument_name=name))), 5.0, clock=lambda: NOW)
    hub = FeedHub([feed])
    markets = list(hub.markets())
    assert all(m.key.market != name or m.rules_text == name for m in markets)


# ---- non-finite values (json Infinity / NaN) ----

def _raw(body: str):  # type: ignore[no-untyped-def]
    return lambda request: httpx.Response(200, content=body.encode(), headers={"content-type": "application/json"})


@pytest.mark.parametrize("bad", ["Infinity", "-Infinity", "NaN"])
def test_feed_rejects_non_finite(bad: str) -> None:
    from test_polymarket_feed import FED_SLUG, poly_router

    from mercatrix.feeds.polymarket import PolymarketFeed

    t = TARGET
    # Deribit: mark_iv, underlying_price, open_interest
    for field in ("mark_iv", "underlying_price", "open_interest"):
        text = ('{"result": [{"instrument_name": "BTC-18DEC26-60000-C", "mark_iv": 50.0, '
                '"underlying_price": 90000.0, "open_interest": 10.0, "creation_timestamp": 1796464740000}]}')
        text = text.replace(f'"{field}": {"50.0" if field == "mark_iv" else "90000.0" if field == "underlying_price" else "10.0"}',
                            f'"{field}": {bad}')
        assert bad in text
        feed = DeribitFeed(_client(_raw(text)), 5.0, clock=lambda: NOW)
        hub = FeedHub([feed])
        req = RefRequest(RefKey("deribit", "BTC-18DEC26-60000-C", "60000"), t, 60000.0)
        hub.poll([req])
        assert hub.latest(req.key) is None and hub.is_stale(req.key, NOW, P), field
    # SaucerSwap closeUsd
    text = f'[{{"closeUsd": {bad}, "timestampSeconds": 1796464740}}]'
    hub = FeedHub([PriceModelFeed("SAUCE", SaucerSwapSpot(_client(_raw(text)), 5.0, clock=lambda: NOW), _vol())])
    req = RefRequest(dated_key(RefKey("price_model:SAUCE", "SAUCE-USD", strike_text(0.009)), t), t, 0.009)
    hub.poll([req])
    assert hub.latest(req.key) is None and hub.is_stale(req.key, NOW, P)
    # Chainlink: an enormous answer still gives a finite price or a FeedError, never inf
    spot = ChainlinkSpot(_client(_hashio_huge), 5.0, clock=lambda: NOW)
    try:
        assert math.isfinite(spot.read().price_usd)
    except FeedError:
        pass
    # Polymarket book price
    book = {"bids": [{"price": bad, "size": "10"}], "asks": [{"price": "0.82", "size": "10"}],
            "timestamp": "1796457600000"}
    pf = PolymarketFeed(_client(lambda r: poly_router(r, book)), 5.0, clock=lambda: NOW)  # type: ignore[arg-type]
    pf.refresh()
    with pytest.raises(FeedError):
        pf.quote(RefRequest(RefKey("polymarket", FED_SLUG, None), t, None))


def _hashio_huge(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    w = lambda n: (n % 2**256).to_bytes(32, "big").hex()
    if body["params"][0]["data"] == DECIMALS_SELECTOR:
        result = "0x" + w(0)
    else:
        result = "0x" + "".join(w(x) for x in (1, 2**255 - 1, 1, 1796464740, 1))
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})


def _vol() -> EwmaVol:
    return EwmaVol(sigma0=0.7, halflife_s=3600.0, floor=0.05)


def test_ewma_parameters_have_no_defaults() -> None:
    from mercatrix.feeds.spot import SpotRead  # noqa: F401
    with pytest.raises(TypeError):
        EwmaVol()  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        EwmaVol(sigma0=0.7)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        PriceModelFeed("HBAR", None)  # type: ignore[arg-type,call-arg]


# ---- fix round: deep JSON, response-head deadline, non-finite model output ----

def test_deeply_nested_json_is_feed_error() -> None:
    body = b"[" * 10_000 + b"]" * 10_000
    client = _client(lambda request: httpx.Response(200, content=body))
    with pytest.raises(FeedError):
        request_json(client, "GET", "https://example.test/x", 5.0)
    feed = DeribitFeed(client, 5.0, clock=lambda: NOW)
    hub = FeedHub([feed])
    req = RefRequest(RefKey("deribit", "BTC-18DEC26-60000-C", "60000"), TARGET, 60000.0)
    hub.poll([req])  # must not raise
    assert hub.is_stale(req.key, NOW, P)
    assert list(hub.markets()) == []


_HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Pad: " + b"a" * 30 + b"\r\nContent-Length: 2\r\n\r\n{}"


def _drip_backend(step_s: float):  # type: ignore[no-untyped-def]
    """An in-process network backend: no sockets. The response head arrives one byte per read."""
    import time

    import httpcore

    class Stream(httpcore.NetworkStream):
        def __init__(self) -> None:
            self.buf = bytearray(_HEAD)

        def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            if not self.buf:
                return b""
            time.sleep(step_s)
            b = bytes(self.buf[:1])
            del self.buf[:1]
            return b

        def write(self, buffer: bytes, timeout: float | None = None) -> None:
            pass

        def close(self) -> None:
            pass

        def get_extra_info(self, info: str) -> object:
            return None

    class Backend(httpcore.NetworkBackend):
        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):  # type: ignore[no-untyped-def]
            return Stream()

        def sleep(self, seconds: float) -> None:
            time.sleep(seconds)

    return Backend()


def test_total_deadline_covers_response_head() -> None:
    import time

    from mercatrix.feeds._http import deadline_transport

    client = httpx.Client(transport=deadline_transport(_drip_backend(0.02)))
    t0 = time.monotonic()
    with pytest.raises(FeedError):
        request_json(client, "GET", "http://drip.invalid/", 0.3)  # the head needs about 1.2 s
    assert time.monotonic() - t0 < 0.8
    # The same client still works for a fast server: the deadline is per call, not sticky.
    fast = httpx.Client(transport=deadline_transport(_drip_backend(0.0)))
    assert request_json(fast, "GET", "http://drip.invalid/", 5.0) == {}


def test_price_model_rejects_non_finite_output() -> None:
    from mercatrix.feeds.spot import SpotRead

    class Spot:
        def read(self) -> SpotRead:
            return SpotRead(0.2, NOW, NOW, "venue")

    feed = PriceModelFeed("HBAR", Spot(), EwmaVol(1e300, 3600.0, 0.05))
    feed.refresh()
    req = RefRequest(dated_key(RefKey("price_model:HBAR", "HBAR-USD", strike_text(0.25)), TARGET), TARGET, 0.25)
    with pytest.raises(FeedError):
        feed.quote(req)
