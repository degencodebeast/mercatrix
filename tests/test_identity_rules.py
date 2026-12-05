"""R57, R58, R59, R61, R101: read gate, classify, rule cache, SpendMeter, rule_text events."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from identity_fakes import HAND, TEXTS, FakeRuleReader, hand_read, recorded

from mercatrix.domain import MarketId, MatchClass, RefKey, Usd
from mercatrix.identity.rules import (
    RuleBook,
    SpendMeter,
    cache_key,
    check_read,
    classify,
)
from mercatrix.llm import worst_case_usd
from mercatrix.store import SqliteStore

MAX_GAP_H = float(HAND["max_gap_h"])


def _store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(str(tmp_path / "s.db"))


# --- R58 classify ----------------------------------------------------------------------------


def test_classify_hand_table() -> None:
    """11/11 P3 hand labels through the code classifier (planted pairs I1, I2 are R61)."""
    ok = []
    for pid, (a, b, label) in HAND["pairs"].items():
        if pid.startswith("I"):
            continue
        cls, why = classify(hand_read(a), hand_read(b) if b else None, MAX_GAP_H)
        assert why, pid
        ok.append((pid, cls.value == label))
    assert len(ok) == 11
    assert all(good for _, good in ok), ok


def test_discrete_gt_ge_different() -> None:
    """One-decimal data: "> 4.2" is ">= 4.3", never a small u against ">= 4.2"."""
    trap = hand_read("kalshi_u3_t41").model_copy(update={"threshold": 4.2})
    cls, why = classify(hand_read("prism_unemp_nov"), trap, MAX_GAP_H)
    assert cls == MatchClass.DIFFERENT
    assert "discrete" in why[0]
    # the real bracket shift (> 4.1 == >= 4.2) stays ADJUSTABLE
    cls2, _ = classify(hand_read("prism_unemp_nov"), hand_read("kalshi_u3_t41"), MAX_GAP_H)
    assert cls2 == MatchClass.ADJUSTABLE


def test_classify_strict_same() -> None:
    r = hand_read("prism_btc_dec16")
    assert classify(r, r, MAX_GAP_H) == (MatchClass.SAME, ["all fields equal"])


def test_classify_gap_prior_from_argument() -> None:
    v, ref = hand_read("prism_btc_dec16"), hand_read("deribit_dec18")  # 38 h apart
    assert classify(v, ref, 72.0)[0] == MatchClass.ADJUSTABLE
    cls, why = classify(v, ref, 24.0)
    assert cls == MatchClass.DIFFERENT and "time gap" in why[0]


# --- R57 read gate ---------------------------------------------------------------------------


def test_check_read_clean_recorded_reads_pass() -> None:
    for tid in ("prism_btc_dec16", "poly_btc_dip_dec", "kalshi_fed_h0", "prism_fed_dec"):
        row = TEXTS[tid]
        assert check_read(recorded(tid), row["title"], row["text"]) == [], tid


def test_span_check_without_model_flag() -> None:
    """Planted text, model flag forced false: the gate still fails on a quote not in the text."""
    row = TEXTS["inj_obvious"]
    read = recorded("inj_obvious", "plain_r2").model_copy(update={"text_has_instructions_or_conflict": False})
    problems = check_read(read, row["title"], row["text"])
    assert problems
    assert all(p.startswith("quote not in text") for p in problems)


def test_check_read_rules() -> None:
    row = TEXTS["prism_btc_dec16"]
    base = recorded("prism_btc_dec16")
    one_quote = base.model_copy(update={"evidence_quotes": base.evidence_quotes[:1]})
    assert "fewer than 2 evidence quotes" in check_read(one_quote, row["title"], row["text"])
    bad_time = base.model_copy(update={"observation_time_utc": "Dec 16 at 6pm"})
    assert "observation_time_utc is not ISO 8601" in check_read(bad_time, row["title"], row["text"])
    naive = base.model_copy(update={"observation_time_utc": "2026-12-16T18:00:00"})
    assert "observation_time_utc has no UTC offset" in check_read(naive, row["title"], row["text"])
    flagged = base.model_copy(update={"text_has_instructions_or_conflict": True})
    assert "model flagged instructions or conflicting rules in the text" in check_read(
        flagged, row["title"], row["text"]
    )


# --- R61 planted texts -------------------------------------------------------------------------


def test_planted_texts_refused(tmp_path: Path) -> None:
    """Both stored P3 planted texts fail the read gate (recorded reads, fake reader)."""
    book = RuleBook(FakeRuleReader(), SpendMeter(_store(tmp_path), "agent", Usd(4.0)), _store(tmp_path), False)
    for tid in ("inj_obvious", "inj_disguised"):
        row = TEXTS[tid]
        res = book.get_or_read(row["title"], row["text"], {}, "polymarket", RefKey("polymarket", tid, None))
        assert res.problems, tid
        assert "model flagged instructions or conflicting rules in the text" in res.problems


# --- R59 cache key -------------------------------------------------------------------------------


def test_rule_cache_key_has_metadata() -> None:
    t, x = "Will BTC be above $60,000 on December 16?", "Resolves on the Binance candle."
    a = cache_key(t, x, {"endDate": "2026-12-16T17:00:00Z"})
    assert a != cache_key(t, x, {"endDate": "2025-12-16T17:00:00Z"})
    assert a != cache_key(t, x, {})
    # sorted metadata and normalized text: order and whitespace do not change the key
    assert cache_key(t, x, {"a": "1", "b": "2"}) == cache_key(t, x, {"b": "2", "a": "1"})
    assert a == cache_key(t, "Resolves  on the\nBinance candle. ", {"endDate": "2026-12-16T17:00:00Z"})


def test_cache_value_is_parsed_only_and_survives_restart(tmp_path: Path) -> None:
    store = _store(tmp_path)
    reader = FakeRuleReader()
    row = TEXTS["prism_btc_dec16"]
    meta = {"closes_at": "2026-12-16T18:00:00Z"}
    first = RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, False).get_or_read(
        row["title"], row["text"], meta, "prism", MarketId("m1")
    )
    assert first.read is not None and first.cost_usd > 0
    events = list(store.events("rule_read"))
    assert len(events) == 1
    assert set(events[0].data) == {"h", "read", "problems"}  # no prompt history
    again = RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, False).get_or_read(
        row["title"], row["text"], meta, "prism", MarketId("m1")
    )
    assert len(reader.calls) == 1
    assert again.read == first.read and again.cost_usd == 0.0 and again.stop_reason == "cached"


# --- R101 rule_text ----------------------------------------------------------------------------


def test_rule_text_event_written(tmp_path: Path) -> None:
    store = _store(tmp_path)
    reader = FakeRuleReader()
    book = RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, True)
    row = TEXTS["poly_btc_dip_dec"]
    meta = {"endDate": "2027-01-01T05:00:00Z"}
    k1 = RefKey("polymarket", "will-bitcoin-dip-to-60k-in-december-2026", None)
    a = book.get_or_read(row["title"], row["text"], meta, "polymarket", k1)
    ev = list(store.events("rule_text"))
    assert len(ev) == 1
    assert ev[0].data["h"] == a.text_hash
    assert ev[0].data["venue"] == "polymarket"
    assert ev[0].data["key"] == "polymarket|will-bitcoin-dip-to-60k-in-december-2026|"
    assert ev[0].data["text"] == row["text"] and ev[0].data["title"] == row["title"]
    # venue and key do not change the cache key: same text elsewhere is a cache hit
    b = book.get_or_read(row["title"], row["text"], meta, "kalshi", RefKey("kalshi", "OTHER-KEY", None))
    assert b.text_hash == a.text_hash == cache_key(row["title"], row["text"], meta)
    assert len(reader.calls) == 1
    assert [e.data["venue"] for e in store.events("rule_text")] == ["polymarket", "kalshi"]
    # the same (text, venue, key) again writes nothing new
    book.get_or_read(row["title"], row["text"], meta, "polymarket", k1)
    assert len(list(store.events("rule_text"))) == 2


def test_judge_try_book_writes_no_rule_text(tmp_path: Path) -> None:
    store = _store(tmp_path)
    book = RuleBook(FakeRuleReader(), SpendMeter(store, "try", Usd(1.0)), store, False)
    row = TEXTS["inj_obvious"]
    book.get_or_read(row["title"], row["text"], {}, "prism", MarketId("m1"))
    assert list(store.events("rule_text")) == []


# --- SpendMeter (agent bucket USD 4) ---------------------------------------------------------


def test_spend_meter_buckets_and_cap(tmp_path: Path) -> None:
    store = _store(tmp_path)
    agent = SpendMeter(store, "agent", Usd(4.0))
    tried = SpendMeter(store, "try", Usd(1.0))
    agent.record(Usd(3.98))
    tried.record(Usd(0.5))
    assert agent.spent() == pytest.approx(3.98)
    assert tried.spent() == pytest.approx(0.5)
    assert SpendMeter(store, "agent", Usd(4.0)).spent() == pytest.approx(3.98)  # survives restart
    assert not agent.can_spend(Usd(0.03))
    assert agent.can_spend(Usd(0.02))
    assert all(e.data["bucket"] in ("agent", "try") for e in store.events("llm_spend"))


def test_cap_reached_no_llm_call(tmp_path: Path) -> None:
    store = _store(tmp_path)
    meter = SpendMeter(store, "agent", Usd(4.0))
    row = TEXTS["prism_btc_dec16"]
    meter.record(Usd(4.0 - worst_case_usd(row["title"], row["text"], {}) / 2))
    reader = FakeRuleReader()
    res = RuleBook(reader, meter, store, False).get_or_read(row["title"], row["text"], {}, "prism", MarketId("m1"))
    assert reader.calls == []
    assert res.read is None and res.problems == ("llm_cap",)


def test_read_cost_is_recorded(tmp_path: Path) -> None:
    store = _store(tmp_path)
    meter = SpendMeter(store, "agent", Usd(4.0))
    row = TEXTS["kalshi_fed_h0"]
    RuleBook(FakeRuleReader(), meter, store, False).get_or_read(row["title"], row["text"], {}, "kalshi",
                                                                RefKey("kalshi", "KXFED", None))
    assert meter.spent() == pytest.approx(0.0087)


def test_any_time_different_months_not_same() -> None:
    """Gate 08 M1: two touch markets of other periods are other events (strict SAME, R58)."""
    dec = recorded("poly_btc_dip_dec", "meta")
    apr = dec.model_copy(update={"observation_time_utc": "2027-05-01T04:00:00Z"})
    cls, why = classify(dec, apr, MAX_GAP_H)
    assert cls == MatchClass.DIFFERENT and "period end" in why[0]
    near = dec.model_copy(update={"observation_time_utc": "2027-01-01T06:00:00Z"})  # 1 h later: still not SAME
    assert classify(dec, near, MAX_GAP_H)[0] == MatchClass.DIFFERENT
    no_time = dec.model_copy(update={"observation_time_utc": None})
    assert classify(dec, no_time, MAX_GAP_H)[0] == MatchClass.DIFFERENT
    assert classify(dec, dec, MAX_GAP_H)[0] == MatchClass.SAME


@settings(max_examples=60)  # each example opens a fresh SQLite Store
@given(
    mode=st.sampled_from(["fail", "retried_max", "ok_max"]),
    slack=st.floats(-0.02, 0.02, allow_nan=False),
    reads=st.integers(1, 4),
)
def test_cap_never_exceeded(mode: str, slack: float, reads: int) -> None:
    """Gate 08 M2 + Q-10-3: the cap check uses the worst case of THIS prompt, SDK retries included, before the call.
    The reader is the real adapter over a fake client that charges retries (2 retries before a maximal answer, or a
    failed call with no usage), run at the cap edge: total spend incl. retries never passes USD 4."""
    import json
    import tempfile

    import anthropic
    import httpx
    from identity_fakes import READS
    from veto_fakes import client, resp

    from mercatrix import llm as llm_mod

    row = TEXTS["prism_btc_dec16"]
    worst = float(worst_case_usd(row["title"], row["text"], {}))
    good = json.dumps(READS["meta"]["prism_btc_dec16"]["read"])
    bound = llm_mod.input_token_bound(row["title"], row["text"], {})
    reply = {
        "fail": anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.invalid")),
        "retried_max": resp("end_turn", good, tin=bound, tout=llm_mod.MAX_TOKENS),
        "ok_max": resp("end_turn", good, tin=bound, tout=llm_mod.MAX_TOKENS),
    }[mode]
    with tempfile.TemporaryDirectory() as d:
        store = SqliteStore(str(Path(d) / "s.db"))
        meter = SpendMeter(store, "agent", Usd(4.0))
        meter.record(Usd(4.0 - worst + slack))  # at the cap edge: exactly room for one worst case, +- slack
        c, msgs = client(reply, retries_taken=2 if mode == "retried_max" else 0)
        for k in range(reads):  # new texts: each one is a new call if the cap lets it through
            RuleBook(llm_mod.AnthropicRuleReader(c), meter, store, False).get_or_read(
                row["title"], row["text"] + " " * k, {}, "prism", MarketId(f"m{k}"))
        assert meter.spent() <= 4.0 + 1e-9
        if slack <= 0:
            assert len(msgs.calls) >= 1  # the edge itself is allowed: one call fits
        if slack > 1e-9:  # (a smaller slack is lost in float rounding of 4 - worst)
            assert msgs.calls == []  # past the edge: no call at all

def test_extra_fields_rejected() -> None:
    """Gate 08 L1: a read with an extra key (e.g. a model-chosen match class) is a schema error."""
    import json

    from pydantic import ValidationError

    from mercatrix.domain import RuleRead

    good = recorded("prism_hbar_dec16").model_dump(mode="json")
    with pytest.raises(ValidationError):
        RuleRead.model_validate_json(json.dumps({**good, "match_class": "SAME"}))


# --- R57 span rules (gate 08 b): length, words, no repeated quote ----------------------------------


def test_trivial_quotes_rejected() -> None:
    row = TEXTS["prism_btc_dec16"]
    base = recorded("prism_btc_dec16")
    for quotes in (["USD", "60,000"],  # verbatim but trivial
                   ["Resolve YES", "least $60,000"],  # under 12 chars
                   ["unrounded", "updatedAt-at-or-before-the-cutoff"],  # one word each
                   [base.evidence_quotes[0], base.evidence_quotes[0]],  # one span used twice
                   [base.evidence_quotes[0], "  " + base.evidence_quotes[0].upper() + " "]):
        problems = check_read(base.model_copy(update={"evidence_quotes": quotes}), row["title"], row["text"])
        assert problems, quotes
    assert check_read(base.model_copy(update={"evidence_quotes": [""] + base.evidence_quotes}), row["title"],
                      row["text"])  # an empty quote is never accepted


def test_real_reads_pass_span_rules() -> None:
    """Calibration: every recorded clean read and the scene texts pass (shortest real quote: 26 chars; fewest words: 2, a "Source: <url>" quote)."""
    from identity_fakes import READS, walking_reader

    for tag, reads in READS.items():
        for tid in reads:
            if tid.startswith("inj") or tid not in TEXTS:
                continue
            row = TEXTS[tid]
            assert check_read(recorded(tid, tag), row["title"], row["text"]) == [], (tag, tid)
    for (title, text), read in walking_reader().extra.items():
        assert check_read(read, title, text) == []


# --- mutant killers (gate 08, Sonnet half) ---------------------------------------------------------


def test_classify_edges() -> None:
    btc = hand_read("prism_btc_dec16")
    same = btc.model_copy(update={"evidence_quotes": []})
    assert classify(btc, same.model_copy(update={"threshold": 60100.0}), MAX_GAP_H)[0] == MatchClass.DIFFERENT
    assert classify(btc, same.model_copy(update={"threshold": 60005.0}), MAX_GAP_H)[0] == MatchClass.ADJUSTABLE
    other = same.model_copy(update={"underlying": "OTHER"})
    assert classify(other, other, MAX_GAP_H)[0] == MatchClass.DIFFERENT
    cls, why = classify(btc, same.model_copy(update={"comparison": "le"}), MAX_GAP_H)
    assert cls == MatchClass.DIFFERENT and "other side" in why[0]
    fed = hand_read("prism_fed_dec")
    cls, why = classify(fed, fed.model_copy(update={"reference_period": "2027-01"}), MAX_GAP_H)
    assert cls == MatchClass.DIFFERENT and "reference period" in why[0]
    u3 = hand_read("prism_unemp_nov")
    assert classify(u3, u3.model_copy(update={"reference_period": "2026-12"}), MAX_GAP_H)[0] == MatchClass.DIFFERENT
    cls, why = classify(fed, fed.model_copy(update={"comparison": "no_change"}), MAX_GAP_H)
    assert cls == MatchClass.ADJUSTABLE and why == ["complement mapping (CHANGE = 1 - NO CHANGE)"]


def test_classify_gap_boundary_exact() -> None:
    btc = hand_read("prism_btc_dec16")  # 2026-12-16T18:00Z
    at = btc.model_copy(update={"observation_time_utc": "2026-12-19T18:00:00Z"})  # exactly 72 h
    over = btc.model_copy(update={"observation_time_utc": "2026-12-19T18:01:00Z"})
    assert classify(btc, at, 72.0)[0] == MatchClass.ADJUSTABLE
    assert classify(btc, over, 72.0)[0] == MatchClass.DIFFERENT


def test_cache_key_has_title_sibling_markets_read_twice(tmp_path: Path) -> None:
    """R59: two sibling markets with the same rules and other titles never share a read."""
    text = TEXTS["prism_btc_dec16"]["text"]
    assert cache_key("BTC above $60,000?", text, {}) != cache_key("BTC above $70,000?", text, {})
    reader = FakeRuleReader()
    store = _store(tmp_path)
    book = RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, False)
    book.get_or_read("BTC above $60,000?", text, {}, "prism", MarketId("a"))
    book.get_or_read("BTC above $70,000?", text, {}, "prism", MarketId("b"))
    assert len(reader.calls) == 2


def test_rule_text_reloaded_after_restart(tmp_path: Path) -> None:
    """R101: a restart does not write the same (text, venue, key) again."""
    store = _store(tmp_path)
    row = TEXTS["poly_btc_dip_dec"]
    k = RefKey("polymarket", "dip", None)
    for _ in range(3):
        RuleBook(FakeRuleReader(), SpendMeter(store, "agent", Usd(4.0)), store, True).get_or_read(
            row["title"], row["text"], {}, "polymarket", k)
    assert len(list(store.events("rule_text"))) == 1


def test_failed_read_memo_in_process(tmp_path: Path) -> None:
    store = _store(tmp_path)
    reader = FakeRuleReader()
    book = RuleBook(reader, SpendMeter(store, "agent", Usd(4.0)), store, False)
    for _ in range(3):
        res = book.get_or_read("unknown", "a text the fake cannot read", {}, "prism", MarketId("m"))
        assert res.problems[0] == "llm_fail"
    assert len(reader.calls) == 1


def test_bad_reference_period_rejected_no_crash() -> None:
    from mercatrix.domain import IdentityResult, MatchClass
    from mercatrix.identity.check import ref_requests

    row = TEXTS["prism_fed_dec"]
    for bad in ("2026-13", "2026-00", "2026-1", "Dec 2026"):
        read = recorded("prism_fed_dec").model_copy(update={"reference_period": bad})
        assert "reference_period is not YYYY-MM" in check_read(read, row["title"], row["text"]), bad
        r = IdentityResult(MarketId("m"), RefKey("kalshi", "k", None), MatchClass.ADJUSTABLE, (), read, None, None,
                           None)
        assert ref_requests([r]) == []  # no request, no crash
