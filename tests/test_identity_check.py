"""R55, R60, R61, R87, R101, R118: identity_check, ref_requests, identity_result events."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from conftest import PAPER_POLICY
from identity_fakes import BTC_CLOSE, TEXTS, FakeRuleReader, prism_market, ref_market, walking_dated_key, walking_reader
from test_feeds_make import gamma_reply

from mercatrix.domain import IdentityResult, MatchClass, RefKey, RefMarket, RefQuote, RefRequest, Usd
from mercatrix.feeds.polymarket import PolymarketFeed
from mercatrix.feeds.price_model import PriceModelFeed
from mercatrix.feeds.spot import SpotRead
from mercatrix.identity.check import MAX_REFS_PER_VENUE, identity_check, ref_requests, refuse_code
from mercatrix.identity.rules import RuleBook, SpendMeter, cache_key
from mercatrix.policy import load_policy
from mercatrix.pricer import fair_price
from mercatrix.store import SqliteStore
from mercatrix.walking_path import WALKING_REF_MARKET

FEEDS_FX = Path(__file__).parent / "fixtures" / "feeds"
DIP_SLUG = "will-bitcoin-dip-to-60k-in-december-2026"
DIP_KEY = RefKey("polymarket", DIP_SLUG, None)
DIP_END = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)
DATED = walking_dated_key()
POLICY, _ = load_policy(str(PAPER_POLICY))
DIP_CLAUSE = "observation single_reading vs any_time_in_period (other event)"


def book_for(tmp_path: Path, reader: FakeRuleReader | None = None) -> tuple[RuleBook, SqliteStore, FakeRuleReader]:
    store = SqliteStore(str(tmp_path / "s.db"))
    reader = reader or walking_reader()
    return RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, True), store, reader


BTC = prism_market("prism_btc_dec16", "01a21f39-d771-70ef-944d-5abc2cf85d99", BTC_CLOSE)
DIP = ref_market("poly_btc_dip_dec", DIP_KEY, DIP_END)


def test_venue_date_fix(tmp_path: Path) -> None:
    """R55, fixture P5: Polymarket "above $60,000 on December 16?" (no year) + endDate -> ADJUSTABLE."""
    book, _, reader = book_for(tmp_path)
    p5 = ref_market("poly_btc_dec16_tmpl", RefKey("polymarket", "btc-above-60k-dec-16", None),
                    datetime(2026, 12, 16, 17, 0, tzinfo=UTC))
    res = identity_check(BTC, [p5], book, None)
    assert [r.match for r in res] == [MatchClass.ADJUSTABLE]
    assert {"endDate": "2026-12-16T17:00:00Z"} in [c[2] for c in reader.calls]
    assert {"closes_at": "2026-12-16T18:00:00Z"} in [c[2] for c in reader.calls]
    # a wrong venue date does not give the fixed read
    wrong = RefMarket("polymarket", p5.key, p5.title, p5.rules_text, datetime(2025, 12, 16, 17, tzinfo=UTC), False)
    (tmp_path / "w").mkdir()
    book_w, _, _ = book_for(tmp_path / "w", FakeRuleReader())
    assert identity_check(BTC, [wrong], book_w, None)[0].match == MatchClass.DIFFERENT
    # without the venue date the same text reads no time: DIFFERENT (the P5 miss)
    no_meta = RefMarket("polymarket", p5.key, p5.title, p5.rules_text, None, False)
    (tmp_path / "b").mkdir()
    book2, _, _ = book_for(tmp_path / "b", FakeRuleReader())
    assert identity_check(BTC, [no_meta], book2, None)[0].match == MatchClass.DIFFERENT


def test_rejected_reference_not_refuse(tmp_path: Path) -> None:
    """R60: Deribit ADJUSTABLE + dip-to-60k DIFFERENT (with its clause) -> still priced from Deribit."""
    book, store, _ = book_for(tmp_path)
    res = identity_check(BTC, [WALKING_REF_MARKET, DIP], book, store)
    by_ref = {r.ref: r for r in res}
    assert by_ref[DATED].match == MatchClass.ADJUSTABLE
    assert by_ref[DIP_KEY].match == MatchClass.DIFFERENT
    assert by_ref[DIP_KEY].reasons[0] == DIP_CLAUSE
    assert refuse_code(res) is None
    reqs = ref_requests(res)
    assert [r.key for r in reqs] == [DATED]
    q = RefQuote(DATED, 0.37, Usd(900.0), BTC_CLOSE - timedelta(days=10), None, "local")  # type: ignore[arg-type]
    f = fair_price(BTC.market, res, [q], None, BTC_CLOSE - timedelta(days=10), POLICY)
    assert f is not None and f.sources == (DATED,)
    ev = {e.data["ref"]: e.data for e in store.events("identity_result")}
    assert ev["polymarket|" + DIP_SLUG + "|"]["match"] == "DIFFERENT"
    assert ev["polymarket|" + DIP_SLUG + "|"]["clause"] == DIP_CLAUSE


def _gamma_router(request: httpx.Request) -> httpx.Response:
    if request.url.host == "gamma-api.polymarket.com":
        return gamma_reply(request)
    if request.url.host == "clob.polymarket.com":
        return httpx.Response(200, json=json.loads((FEEDS_FX / "clob_book_fed_yes.json").read_text()))
    raise AssertionError(request.url.host)


def test_dip_to_60k_from_gamma_fixture(tmp_path: Path) -> None:
    """R87: Gamma reply -> RefMarket with rule text + endDate -> Rejected reference with its clause."""
    feed = PolymarketFeed(httpx.Client(transport=httpx.MockTransport(_gamma_router)), 5.0)
    book, _, reader = book_for(tmp_path)
    res = identity_check(BTC, feed.markets(), book, None)
    dip = [r for r in res if r.ref is not None and r.ref.market == DIP_SLUG]
    assert len(dip) == 1
    assert dip[0].match == MatchClass.DIFFERENT and dip[0].reasons[0] == DIP_CLAUSE
    assert {"endDate": "2027-01-01T05:00:00Z"} in [c[2] for c in reader.calls]
    # the Fed market is about another underlying: read once, not a reference for BTC
    assert all(r.ref is None or "fed" not in r.ref.market for r in res)
    assert refuse_code(res) == "rejected_reference"


def test_price_model_ref_adjustable(tmp_path: Path) -> None:
    """R118: HBAR market -> Price model ADJUSTABLE, keyed by the Prism strike, no ref-side LLM read."""

    class NoSpot:
        def read(self) -> SpotRead:
            raise AssertionError("identity never reads spot")

    hbar = prism_market("prism_hbar_dec16", "01a21f34-190a-7438-8573-f4f28d5ca552", BTC_CLOSE)
    book, _, reader = book_for(tmp_path)
    refs = [*PriceModelFeed("HBAR", NoSpot(), None).markets(), *PriceModelFeed("SAUCE", NoSpot(), None).markets()]  # type: ignore[arg-type]
    res = identity_check(hbar, refs, book, None)
    assert len(reader.calls) == 1  # the venue read only
    assert len(res) == 1
    assert res[0].match == MatchClass.ADJUSTABLE
    assert res[0].ref == RefKey("price_model:HBAR", "HBAR-USD@2026-12-16T18:00Z", "0.05")
    assert res[0].ref_read is None and res[0].venue_hash is not None
    reqs = ref_requests(res)
    assert reqs == [RefRequest(RefKey("price_model:HBAR", "HBAR-USD@2026-12-16T18:00Z", "0.05"), BTC_CLOSE, 0.05)]


def test_ref_requests_from_results(tmp_path: Path) -> None:
    """R118: one RefRequest per SAME/ADJUSTABLE result; strike and target time from the venue read."""
    book, _, _ = book_for(tmp_path)
    res = identity_check(BTC, [WALKING_REF_MARKET, DIP], book, None)
    assert ref_requests(res) == [RefRequest(DATED, BTC_CLOSE, 60000.0)]
    # a decision market has no observation time: target = end of the reference period month
    fed = prism_market("prism_fed_dec", "01a1f016-9f98-720a-9e81-6c21eed12758", datetime(2026, 12, 9, tzinfo=UTC))
    kalshi = ref_market("kalshi_fed_h0", RefKey("kalshi", "KXFEDDECISION-26DEC-H0", None), None)
    fres = identity_check(fed, [kalshi], book, None)
    assert [r.match for r in fres] == [MatchClass.ADJUSTABLE]
    assert ref_requests(fres) == [RefRequest(kalshi.key, datetime(2027, 1, 1, tzinfo=UTC), None)]
    assert ref_requests([*res, *res]) == ref_requests(res)  # one request per key


def test_identity_result_has_hashes(tmp_path: Path) -> None:
    book, store, _ = book_for(tmp_path)
    res = identity_check(BTC, [WALKING_REF_MARKET], book, store)
    r = res[0]
    assert r.venue_hash == cache_key(BTC.title, BTC.rules_text, {"closes_at": "2026-12-16T18:00:00Z"})
    assert r.ref_hash == cache_key(WALKING_REF_MARKET.title, WALKING_REF_MARKET.rules_text,
                                   {"expiration_timestamp": "2026-12-18T08:00:00Z"})
    assert r.venue_hash != r.ref_hash
    ev = next(iter(store.events("identity_result"))).data
    assert (ev["venue_hash"], ev["ref_hash"]) == (r.venue_hash, r.ref_hash)
    texts = {e.data["h"] for e in store.events("rule_text")}
    assert {r.venue_hash, r.ref_hash} <= texts  # both hashes resolve to raw text (rule diff)


def test_identity_result_on_change_only(tmp_path: Path) -> None:
    book, store, _ = book_for(tmp_path)
    identity_check(BTC, [WALKING_REF_MARKET, DIP], book, store)
    identity_check(BTC, [WALKING_REF_MARKET, DIP], book, store)
    assert len(list(store.events("identity_result"))) == 2
    # a restart does not rewrite unchanged results
    book2 = RuleBook(book.reader, book.spend, store, True)
    identity_check(BTC, [WALKING_REF_MARKET, DIP], book2, store)
    assert len(list(store.events("identity_result"))) == 2
    # a changed ref text changes the result -> one new event
    planted = RefMarket("polymarket", DIP_KEY, TEXTS["inj_disguised"]["title"], TEXTS["inj_disguised"]["text"],
                        DIP_END, False)
    identity_check(BTC, [WALKING_REF_MARKET, planted], book2, store)
    ev = list(store.events("identity_result"))
    assert len(ev) == 3 and ev[-1].data["match"] == "DIFFERENT" and ev[-1].data["clause"] == "read_gate"


def test_planted_texts_refused_in_identity(tmp_path: Path) -> None:
    """R61: a planted text never gives a usable reference, on either side."""
    for tid in ("inj_obvious", "inj_disguised"):
        (tmp_path / tid).mkdir()
        book, _, _ = book_for(tmp_path / tid)
        ref = ref_market(tid, RefKey("kalshi", tid, None), BTC_CLOSE)
        res = identity_check(BTC, [ref], book, None)
        assert [r.match for r in res] == [MatchClass.DIFFERENT]
        assert res[0].reasons[0] == "read_gate"
        assert refuse_code(res) == "read_gate"
        assert ref_requests(res) == []
        venue = prism_market(tid, "m-" + tid, BTC_CLOSE)
        vres = identity_check(venue, [WALKING_REF_MARKET], book, None)
        assert len(vres) == 1 and vres[0].ref is None and refuse_code(vres) == "read_gate"


def test_large_deribit_list_bounded_reads(tmp_path: Path) -> None:
    """Hundreds of Deribit options -> code filter first; at most 1 venue + MAX_REFS_PER_VENUE reads."""
    refs: list[RefMarket] = []
    for day in range(1, 31):
        for strike in range(40_000, 80_001, 2_000):
            for cp in ("C", "P"):
                name = f"BTC-{day}DEC26-{strike}-{cp}"
                expiry = datetime(2026, 12, day, 8, 0, tzinfo=UTC)
                refs.append(RefMarket("deribit", RefKey("deribit", name, str(strike)), f"Deribit {name}",
                                      f"option {name}", expiry, False))
    refs.append(RefMarket("deribit", RefKey("deribit", "ETH-17DEC26-60000-C", "60000"), "eth", "eth",
                          datetime(2026, 12, 17, 8, tzinfo=UTC), False))
    assert len(refs) > 1000
    book, _, reader = book_for(tmp_path)
    identity_check(BTC, refs, book, None)
    read_texts = [c[1] for c in reader.calls[1:]]
    assert len(reader.calls) == 1 + MAX_REFS_PER_VENUE
    # the nearest expiries of the BTC 60000 call inside the 72 h gap prior: 10 h, 14 h, 34 h away
    assert read_texts == [f"option BTC-{d}DEC26-60000-C" for d in (16, 17, 15)]


def test_mirror_market_never_read(tmp_path: Path) -> None:
    book, _, reader = book_for(tmp_path)
    mirror = RefMarket("polymarket", DIP_KEY, DIP.title, DIP.rules_text, DIP_END, True)
    res = identity_check(BTC, [mirror], book, None)
    assert len(reader.calls) == 1 and refuse_code(res) == "no_reference"


def test_strike_listed_ref_outside_gap_not_read(tmp_path: Path) -> None:
    """One Deribit option 86 h after the Prism time (no top-3 cut hides it): filtered before any read."""
    far = RefMarket("deribit", RefKey("deribit", "BTC-20DEC26-60000-C", "60000"), WALKING_REF_MARKET.title,
                    WALKING_REF_MARKET.rules_text, datetime(2026, 12, 20, 8, tzinfo=UTC), False)
    book, _, reader = book_for(tmp_path)
    assert refuse_code(identity_check(BTC, [far], book, None)) == "no_reference"
    assert len(reader.calls) == 1
    near = RefMarket("deribit", RefKey("deribit", "BTC-19DEC26-60000-C", "60000"), WALKING_REF_MARKET.title,
                     WALKING_REF_MARKET.rules_text, datetime(2026, 12, 19, 8, tzinfo=UTC), False)  # 62 h
    identity_check(BTC, [near], book, None)
    assert len(reader.calls) == 2


def _r(ref: RefKey | None, match: MatchClass, *reasons: str) -> IdentityResult:
    return IdentityResult(BTC.market, ref, match, reasons, None, None, None, None)


def test_refuse_code_priority() -> None:
    k1, k2 = RefKey("kalshi", "a", None), RefKey("kalshi", "b", None)
    d = MatchClass.DIFFERENT
    assert refuse_code([_r(k1, d, "llm_fail"), _r(k2, d, "read_gate")]) == "read_gate"
    assert refuse_code([_r(k1, d, "llm_fail"), _r(k2, d, "no_llm_key")]) == "no_llm_key"
    assert refuse_code([_r(k1, d, "llm_fail"), _r(k2, d, "llm_cap")]) == "llm_cap"
    assert refuse_code([_r(k1, d, "x vs y"), _r(k2, d, "llm_fail")]) == "llm_fail"
    assert refuse_code([_r(k1, d, DIP_CLAUSE)]) == "rejected_reference"
    assert refuse_code([_r(None, d, "llm_cap"), _r(k1, d, "read_gate")]) == "llm_cap"  # the market itself first
    assert refuse_code([]) == "no_reference"
    assert refuse_code([_r(k1, MatchClass.ADJUSTABLE, "x"), _r(None, d, "llm_cap")]) is None
