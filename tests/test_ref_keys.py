"""Gate 08 B1 (R1, R118, R6): a model-priced reference key carries the Prism target time."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from identity_fakes import BTC_CLOSE, prism_market, shifted_prism, walking_reader
from test_feeds_make import router as feed_router
from test_records import EXTRAS, HASH, UAID, _worst_decision

from mercatrix.domain import DecisionKind, RefKey, Usd
from mercatrix.feeds.hub import make_feeds
from mercatrix.feeds.keys import base_market, dated_key, key_text, record_ref, strike_text
from mercatrix.feeds.price_model import PriceModelFeed
from mercatrix.identity.check import identity_check, ref_requests
from mercatrix.identity.rules import RuleBook, SpendMeter
from mercatrix.policy import Policy
from mercatrix.records import MAX_RECORD_BYTES, encode
from mercatrix.store import SqliteStore
from mercatrix.walking_path import WALKING_REF_KEY, WALKING_REF_MARKET


def _book(tmp_path: Path, extra_days: tuple[int, ...] = (), text_id: str = "prism_btc_dec16"):  # type: ignore[no-untyped-def]
    reader = walking_reader()
    markets = []
    for d in extra_days:
        m, r = shifted_prism(d, f"m{d}", text_id)
        reader.extra[(m.title, m.rules_text)] = r
        markets.append(m)
    store = SqliteStore(str(tmp_path / "s.db"))
    return RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, True), reader, markets


def test_key_functions_round_trip() -> None:
    k = dated_key(WALKING_REF_KEY, BTC_CLOSE)
    assert k.market == "BTC-18DEC26-60000-C@2026-12-16T18:00Z" and k.strike_or_bucket == "60000"
    assert base_market(k) == WALKING_REF_KEY.market and base_market(WALKING_REF_KEY) == WALKING_REF_KEY.market
    with pytest.raises(ValueError):
        dated_key(k, BTC_CLOSE)
    assert [strike_text(x) for x in (60000.0, 0.05, 59999.99)] == ["60000", "0.05", "59999.99"]


def test_same_strike_two_dates_two_keys(tmp_path: Path) -> None:
    """Price model AND Deribit: same strike, other dates -> other keys -> other quotes."""
    book, _, (d17,) = _book(tmp_path, (17,))
    hub = make_feeds(Policy(mode="PAPER"), None, transport=httpx.MockTransport(feed_router))  # type: ignore[arg-type]
    refs = list(hub.markets())
    d16 = prism_market("prism_btc_dec16", "m16", BTC_CLOSE)
    r16 = [r for r in identity_check(d16, refs, book, None) if r.ref and r.ref.venue == "deribit"
           and base_market(r.ref) == WALKING_REF_KEY.market]
    r17 = [r for r in identity_check(d17, refs, book, None) if r.ref and r.ref.venue == "deribit"
           and base_market(r.ref) == WALKING_REF_KEY.market]
    assert len(r16) == len(r17) == 1 and r16[0].ref != r17[0].ref
    reqs = ref_requests([*r16, *r17])
    hub.poll(reqs)
    q16, q17 = hub.latest(reqs[0].key), hub.latest(reqs[1].key)
    assert q16 is not None and q17 is not None and q16.yes_prob != q17.yes_prob

    # price model: two HBAR markets, strike 0.05, Dec 16 and Dec 30
    (tmp_path / "h").mkdir()
    hbook, _, (h30,) = _book(tmp_path / "h", (30,), "prism_hbar_dec16")
    h16 = prism_market("prism_hbar_dec16", "h16", BTC_CLOSE)
    pm = PriceModelFeed("HBAR", None, None).markets()  # type: ignore[arg-type]
    a, b = identity_check(h16, pm, hbook, None)[0], identity_check(h30, pm, hbook, None)[0]
    assert a.ref == RefKey("price_model:HBAR", "HBAR-USD@2026-12-16T18:00Z", "0.05")
    assert b.ref == RefKey("price_model:HBAR", "HBAR-USD@2026-12-30T18:00Z", "0.05")


def test_ref_requests_keeps_both_dates(tmp_path: Path) -> None:
    book, _, (d17,) = _book(tmp_path, (17,))
    d16 = prism_market("prism_btc_dec16", "m16", BTC_CLOSE)
    res = [*identity_check(d16, [WALKING_REF_MARKET], book, None),
           *identity_check(d17, [WALKING_REF_MARKET], book, None)]
    reqs = ref_requests(res)
    assert [(r.key, r.target_time) for r in reqs] == [
        (dated_key(WALKING_REF_KEY, BTC_CLOSE), BTC_CLOSE),
        (dated_key(WALKING_REF_KEY, datetime(2026, 12, 17, 18, tzinfo=UTC)), datetime(2026, 12, 17, 18, tzinfo=UTC)),
    ]


def test_same_rule_text_read_once(tmp_path: Path) -> None:
    """The cache is on the text hash, not on RefKey: one Deribit text, two dates -> one ref read."""
    book, reader, (d17,) = _book(tmp_path, (17,))
    identity_check(prism_market("prism_btc_dec16", "m16", BTC_CLOSE), [WALKING_REF_MARKET], book, None)
    identity_check(d17, [WALKING_REF_MARKET], book, None)
    ref_reads = [c for c in reader.calls if c[1] == WALKING_REF_MARKET.rules_text]
    assert len(ref_reads) == 1
    assert len(reader.calls) == 3  # two venue texts + one ref text


LONGEST_KEYS = [
    RefKey("deribit", "BTC-25DEC26-100000-C@2026-12-16T18:00Z", "100000"),
    RefKey("price_model:SAUCE", "SAUCE-USD@2026-12-16T18:00Z", strike_text(0.0123456789)),
    RefKey("polymarket", "will-there-be-no-change-in-fed-interest-rates-after-the-december-2026-meeting-"
                         "20260729232808635", None),
]


def test_record_size_with_dated_ref(tmp_path: Path) -> None:
    """R6 strict: `ref` carries record_ref (<= 32 chars), so the worst record of every kind stays < 1024 bytes;
    the full key is in the identity_result event (`rr` maps it)."""
    refs = [record_ref(k) for k in LONGEST_KEYS]
    assert all(len(r) <= 32 for r in refs) and len(set(refs)) == 3
    for kind in DecisionKind:
        # R130: 3 refs per record in total, used under `ref`, Rejected under `rj`
        n = len(encode(_worst_decision(kind), HASH, UAID, {**EXTRAS[kind], "ref": refs[:1], "rj": refs[1:]}))
        assert n < MAX_RECORD_BYTES, (kind, n)
    # the full key text would not fit
    with pytest.raises(ValueError):
        encode(_worst_decision(DecisionKind.HOLD), HASH, UAID, {**EXTRAS[DecisionKind.HOLD],
                                                               "ref": [key_text(k) for k in LONGEST_KEYS]})
    # identity_result carries both forms
    book, _, _ = _book(tmp_path)
    store = book.store
    identity_check(prism_market("prism_btc_dec16", "m16", BTC_CLOSE), [WALKING_REF_MARKET], book, store)
    ev = next(iter(store.events("identity_result"))).data
    key = dated_key(WALKING_REF_KEY, BTC_CLOSE)
    assert ev["ref"] == key_text(key) and ev["rr"] == record_ref(key)
