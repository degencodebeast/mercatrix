"""Ticket 15, follow-ups from the 09 gate and the 03/09 rebase merge check: each test kills a mutant the gate
reviewers left alive. Pricer clip and Fed mapping (R87, R135), the R134 exit step, record error paths (R6, M2b),
Policy defaults against the shipped TOML (R3), small record and config edges, and the tick's encode-before-send
merge (as_sent re-encode). Test-only: nothing here changes product code."""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import LIVE_POLICY, PAPER_POLICY
from identity_fakes import walking_dated_key
from test_pricer import DERIBIT, HBAR, T0, M, P, ident, quote
from test_strategy import NOW as S_NOW
from test_strategy import SEED as S_SEED
from test_strategy import STRAT, border, fair, own, usable, view
from test_strategy import P as SP
from test_tick import NOW, ApproveAll, Proceed, _build, _records
from walking_feeds import use_recorded_feeds

from mercatrix import review as review_mod
from mercatrix import strategy as strategy_mod
from mercatrix.domain import (
    Decision,
    DecisionKind,
    IdentityResult,
    IntentId,
    MarketId,
    MarketView,
    MatchClass,
    OrderState,
    Prob,
    RefKey,
    StateChange,
    SubmitResult,
    TradingState,
)
from mercatrix.feeds.keys import FED_SLUG, record_ref
from mercatrix.policy import Policy, load_policy
from mercatrix.pricer import fair_price, fed_yes_prob
from mercatrix.records import config_summary, cut_encoded, decode, encode_fields
from mercatrix.records import encode as encode_record
from mercatrix.walking_path import WALKING_MARKET

POLY_FED = RefKey("polymarket", FED_SLUG, None)


# --- (a) per-source u clip: aged quotes clip to u = 1 and weigh the same -----------------------


def test_aged_quotes_clip_to_u_one_and_weigh_equal() -> None:
    """R87: each source's u clips to 1 BEFORE it becomes a weight. Quotes aged 1e9 s and 1e8 s both clip, so the
    weights are equal and F is the plain mean (0.5). Unclipped, the fresher quote would weigh 10x more."""
    ids = [ident(HBAR, MatchClass.SAME), ident(DERIBIT, MatchClass.SAME)]
    quotes = [quote(HBAR, 0.2, age_s=1e9), quote(DERIBIT, 0.8, age_s=1e8)]
    f = fair_price(M, ids, quotes, None, T0, P)
    assert f is not None
    assert f.fair == pytest.approx(0.5, abs=1e-12)
    assert f.u == 1.0  # combined u (1 / sqrt(1 + 1) = 0.707) + disagreement 0.3 clips at 1


def test_one_aged_source_clips_to_u_one() -> None:
    """A single quote aged past clipping carries u = 1 (not an unbounded number), and F is its price."""
    f = fair_price(M, [ident(HBAR, MatchClass.SAME)], [quote(HBAR, 0.3, age_s=1e9)], None, T0, P)
    assert f is not None and f.u == 1.0 and f.fair == pytest.approx(0.3)


# --- (b) fed_yes_prob: an input outside [0, 1] adds nothing -----------------------------------


@pytest.mark.parametrize("bad", [1.5, -0.1, 1.0000001, math.inf, -math.inf, math.nan])
def test_fed_yes_prob_ignores_out_of_range_input(bad: float) -> None:
    """R135: an input outside [0, 1] (or not finite) is not a probability: alone it gives None; beside a good
    one it adds nothing to the mean."""
    refs = [quote(POLY_FED, bad)]
    assert fed_yes_prob("NO_CHANGE", refs) is None and fed_yes_prob("CHANGE", refs) is None
    good = quote(RefKey("kalshi", "H0", None), 0.9)
    assert fed_yes_prob("NO_CHANGE", [*refs, good]) == pytest.approx(0.9)
    assert fed_yes_prob("CHANGE", [*refs, good]) == pytest.approx(0.1)


@pytest.mark.parametrize("edge", [0.0, 1.0])
def test_fed_yes_prob_accepts_the_edges(edge: float) -> None:
    assert fed_yes_prob("NO_CHANGE", [quote(POLY_FED, edge)]) == pytest.approx(edge)
    assert fed_yes_prob("CHANGE", [quote(POLY_FED, edge)]) == pytest.approx(1.0 - edge)


# --- (c) R134 exit step: order mixes ------------------------------------------------------------


def _live_cancels(out: Sequence[Decision]) -> list[Decision]:
    return [d for d in out if d.reprice_phase == "cancel"]


def test_filled_own_order_is_not_cancelled_nor_tagged() -> None:
    """R134: a FILLED order is not live. It gets no cancel, and its (lower) IntentId never becomes the R23 tag:
    the tag is the lowest id among the cancelable (live, not PENDING_CANCEL) orders."""
    filled = own("i-a", "BUY_YES", 50, 0.52, OrderState.FILLED)
    live_ask = own("i-b", "BUY_NO", 56, 0.52)
    out = STRAT.decide(view(None, own_orders=[filled, live_ask]), SP)
    assert [(d.kind, d.code, d.reprice_phase, d.reprice_id) for d in out] == [
        (DecisionKind.REFUSE, "no_usable_reference", "cancel", "i-b")]
    assert "ask" in out[0].reason and "bid" not in out[0].reason.split("cancelled")[1]
    # a FILLED (or CANCELED, FAILED) order alone: nothing to cancel
    for state in (OrderState.FILLED, OrderState.CANCELED, OrderState.FAILED):
        alone = STRAT.decide(view(None, own_orders=[own("i-a", "BUY_YES", 50, 0.52, state)]), SP)
        assert _live_cancels(alone) == [], state


@pytest.mark.parametrize("state", [OrderState.PENDING_CREATE, OrderState.UNKNOWN_SUBMIT, OrderState.PARTIAL,
                                   OrderState.OPEN])
def test_every_live_state_is_cancelled(state: OrderState) -> None:
    """R134: each live state (not PENDING_CANCEL) on an illegal side is cancelled."""
    out = STRAT.decide(view(None, own_orders=[own("i-a", "BUY_YES", 50, 0.52, state)]), SP)
    assert [(d.reprice_phase, d.reprice_id) for d in out] == [("cancel", "i-a")]


def _take_hold() -> Decision:
    """A real take-slot Hold (venue_seed): the Seed account's stale 60c bid against F 30c."""
    v = view(fair(0.30), foreign=[(border("f-1", "BUY_YES", 60, owner=S_SEED), S_NOW - timedelta(minutes=1))])
    d = strategy_mod.decide_take(v, SP)
    assert d is not None and d.take is not None and d.code == "venue_seed"
    return d


def test_take_hold_never_carries_the_cancel() -> None:
    """R134: a Take Hold is not a carrier (its record shows the Take proof). With only a Take Hold in the decisions
    the exit step appends its own Hold `live_order_cancel` and leaves the Take Hold unchanged."""
    take = _take_hold()
    v = view(fair(0.30), own_orders=[own("i-a", "BUY_YES", 50, 0.3)])
    out = strategy_mod._exit_step(v, [take], None, None)
    assert out[0] is take and out[0].reprice_phase is None and out[0].reprice_id is None
    assert [(d.kind, d.code, d.reprice_phase, d.reprice_id) for d in out[1:]] == [
        (DecisionKind.HOLD, "live_order_cancel", "cancel", "i-a")]


def test_exit_step_uses_the_last_plain_decision_as_carrier() -> None:
    """R134: scanning back from the end, the LAST Refuse or Hold without a Take or a phase carries the cancel; the
    Take Hold and the earlier Hold stay as they are."""
    take = _take_hold()
    first = Decision(M, DecisionKind.HOLD, "would_cross", "bid would cross", None, None, None, None, None, None, None)
    last = Decision(M, DecisionKind.HOLD, "resting", "rests", None, None, None, None, None, None, None)
    v = view(fair(0.30), own_orders=[own("i-a", "BUY_YES", 50, 0.3)])
    out = strategy_mod._exit_step(v, [first, last, take], None, None)
    assert out[0] is first and out[2] is take
    assert (out[1].code, out[1].reprice_phase, out[1].reprice_id) == ("resting", "cancel", "i-a")
    assert strategy_mod._finish(v, out[1], None).reason.startswith("cancelled bid 50c; rests")  # F3 (Q-10-7)
    assert len(out) == 3


def test_decision_with_a_phase_is_never_the_carrier() -> None:
    """R134: a Hold that already has a Reprice phase is not overwritten; the exit step appends its own Hold."""
    phased = dataclasses.replace(_hold("odd"), reprice_phase="place", reprice_id=IntentId("i-r"))
    v = view(fair(0.30), own_orders=[own("i-a", "BUY_YES", 50, 0.3)])
    out = strategy_mod._exit_step(v, [phased], None, None)
    assert out[0] is phased and out[0].reprice_phase == "place"
    assert [(d.code, d.reprice_phase, d.reprice_id) for d in out[1:]] == [("live_order_cancel", "cancel", "i-a")]


def test_pending_cancel_order_is_neither_cancelled_nor_tags() -> None:
    """R134 (b) with a lower id: PENDING_CANCEL i-a gets no second cancel and does not become the tag."""
    pending = own("i-a", "BUY_YES", 50, 0.52, OrderState.PENDING_CANCEL)
    out = STRAT.decide(view(None, own_orders=[pending, own("i-b", "BUY_NO", 56, 0.52)]), SP)
    assert [(d.reprice_phase, d.reprice_id) for d in out] == [("cancel", "i-b")]
    assert "bid" not in out[0].reason.split("cancelled")[1]


def test_ready_market_with_exposed_side_adds_its_own_hold() -> None:
    """R134: a `ready` market whose decision is a Reprice PLACE on the bid still has a live ask on a side with no
    legal price (F 97c: no ask). The place Reprice is never the carrier (it keeps its quote and phase); a Hold
    `live_order_cancel` is appended, tagged with the lowest id among ALL cancelable orders (the legal bid's)."""
    bid = own("i-a", "BUY_YES", 94, 0.97)
    ask = own("i-z", "BUY_NO", 99, 0.97)
    v = view(fair(0.97, u=0.005), own_orders=[bid, ask], repricing="ready", reprice_id="i-r")
    out = STRAT.decide(v, SP)
    place = [d for d in out if d.kind == DecisionKind.REPRICE]
    assert len(place) == 1 and place[0].reprice_phase == "place" and place[0].quote is not None
    assert place[0].quote.ask is None and place[0].reprice_id == "i-r"
    carrier = [d for d in out if d.reprice_phase == "cancel"]
    assert [(d.kind, d.code, d.reprice_id) for d in carrier] == [(DecisionKind.HOLD, "live_order_cancel", "i-a")]
    assert "bid 94c" in carrier[0].reason and "ask 99c" in carrier[0].reason  # F3 (Q-10-7): every cancel is named


def test_one_cancel_when_main_already_cancels() -> None:
    """R134 (d): when the market's own Reprice already cancels, the exit step adds nothing (one decision)."""
    moved_bid = own("i-a", "BUY_YES", 40, 0.50)  # far from the new bid: a Reprice cancel from the main path
    ask = own("i-z", "BUY_NO", 99, 0.97)  # no legal ask at F 97c
    out = STRAT.decide(view(fair(0.97, u=0.005), own_orders=[moved_bid, ask]), SP)
    assert len(_live_cancels(out)) == 1
    assert not any(d.code == "live_order_cancel" for d in out)


# --- (d) record error paths (M2b) ---------------------------------------------------------------


class _SpyEx:
    """The executor seam: records what it was asked; `sent` maps a decided Decision's code to what went out."""

    def __init__(self, sent: dict[str, Decision] | None = None) -> None:
        self.applied: list[Decision] = []
        self.sent = sent or {}

    def apply(self, d: Decision) -> list[SubmitResult]:
        self.applied.append(d)
        return [SubmitResult(IntentId(f"i-{len(self.applied)}"), None, "ACCEPTED")]

    def resend_cancels(self, intents: Sequence[IntentId]) -> None:
        return None

    def as_sent(self, d: Decision) -> Decision:
        return self.sent.get(d.code, d)

    def take_halts(self) -> list[tuple[str, str]]:
        return []


class _Scripted:
    def __init__(self, out: list[Decision]) -> None:
        self.out = out

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        return list(self.out) if v.market.market == WALKING_MARKET else []


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, out: list[Decision], ex: _SpyEx) -> Any:
    use_recorded_feeds(monkeypatch)
    ag = _build(tmp_path)
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.reviewer = Proceed(ag.policy, ag.reviewer.llm, ag.store)
    monkeypatch.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    ag.strategy = _Scripted(out)
    ag.startup()  # the real executor does the startup cancel-all; the spy replaces it after
    ag.ex = ex
    return ag


def _hold(code: str, reason: str = "r", fair: float | None = 0.4, market: MarketId = WALKING_MARKET, **kw: Any
          ) -> Decision:
    return Decision(market, DecisionKind.HOLD, code, reason, None, None, None if fair is None else Prob(fair), None,
                    None, None, None, **kw)


def _quote_decision(code: str = "quote") -> Decision:
    from mercatrix.domain import Micros, QuotePair, Usd

    return Decision(WALKING_MARKET, DecisionKind.QUOTE, code, "F 40c", None, None, Prob(0.4), Prob(0.05), Prob(0.02),
                    QuotePair(bid=Micros(10_000), ask=Micros(40_000), size=Usd(1.0)), None)


class _NotJson:
    """A value json.dumps cannot write: the encoder raises TypeError."""


@pytest.mark.parametrize("fault", ["type_error", "unicode_error", "too_large"])
def test_each_encode_error_class_becomes_a_record_error_hold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                            fault: str, no_network: None) -> None:
    """M2b: TypeError (a value json cannot write), UnicodeError (a lone surrogate) and RecordTooLarge each turn the
    Decision into a Hold `record_error`; nothing reaches the executor and no exception leaves the tick."""
    d = {
        "type_error": dataclasses.replace(_hold("pull_x"), reprice_id=_NotJson()),  # type: ignore[arg-type]
        "unicode_error": _hold("pull_x", reason="bad \ud800 text"),
        "too_large": dataclasses.replace(_hold("pull_x"), reprice_id=IntentId("x" * 2000)),
    }[fault]
    ex = _SpyEx()
    ag = _agent(tmp_path, monkeypatch, [d], ex)
    out = ag.tick(NOW)
    assert [(x.kind, x.code) for x in out] == [(DecisionKind.HOLD, "record_error")]
    assert ex.applied == []
    recs = _records(tmp_path)
    assert [(r["k"], r.get("code")) for r in recs] == [("config", None), ("hold", "record_error")]
    assert recs[1]["why"] == "record could not be encoded; nothing sent"


def test_unencodable_state_record_goes_out_with_a_fixed_detail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                              no_network: None) -> None:
    """M2b: a `state` record whose detail cannot be encoded is still written, with the fixed detail; the cause and
    states are kept (the operator must see a HALT)."""
    ag = _agent(tmp_path, monkeypatch, [], _SpyEx())
    change = StateChange(TradingState.ACTIVE, TradingState.HALTED, "reconcile_mismatch", "gate", "bad \ud800 text",
                         NOW)
    ag._submit(change, {"ri": ag.ri})
    rec = _records(tmp_path)[-1]
    assert (rec["k"], rec["fr"], rec["to"], rec["cz"], rec["who"]) == ("state", "ACTIVE", "HALTED",
                                                                       "reconcile_mismatch", "gate")
    assert rec["why"] == "record could not be encoded; nothing sent"


def test_state_record_unencodable_even_with_fixed_detail_is_dropped_quietly(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """M2b: when the state record cannot be encoded even with the fixed detail (a bad `who`), nothing is written
    and nothing is raised; the next record is unaffected."""
    ag = _agent(tmp_path, monkeypatch, [], _SpyEx())
    before = len(_records(tmp_path))
    bad = StateChange(TradingState.ACTIVE, TradingState.HALTED, "reconcile_mismatch", "bad \ud800 who",  # type: ignore[arg-type]
                      "detail", NOW)
    ag._submit(bad, {"ri": ag.ri})
    assert len(_records(tmp_path)) == before
    ag._submit(dataclasses.replace(bad, who="gate"), {"ri": ag.ri})
    assert len(_records(tmp_path)) == before + 1


def test_unencodable_non_state_record_gets_no_second_try(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         no_network: None) -> None:
    """The fixed-detail fallback is for `state` records only: a bad Decision passed to `_submit` writes nothing."""
    ag = _agent(tmp_path, monkeypatch, [], _SpyEx())
    before = len(_records(tmp_path))
    ag._submit(_hold("x", reason="bad \ud800 text"), {"ri": ag.ri})
    assert len(_records(tmp_path)) == before


# --- (e) Policy dataclass defaults equal the shipped TOML ---------------------------------------


@pytest.mark.parametrize("path", [PAPER_POLICY, LIVE_POLICY], ids=["paper", "live"])
def test_policy_defaults_equal_shipped_toml(path: Path) -> None:
    """R3: a field the file does not set would fall back to the dataclass default; the shipped files set every
    field, and each default equals the shipped value, so the two never drift apart."""
    shipped, _ = load_policy(str(path))
    # scheduled_events (ticket 20) defaults to none: a missing list never widens; the files carry their own events
    assert dataclasses.replace(Policy(mode=shipped.mode), scheduled_events=shipped.scheduled_events) == shipped
    for f in dataclasses.fields(Policy):
        if f.name != "scheduled_events":
            assert getattr(Policy(mode=shipped.mode), f.name) == getattr(shipped, f.name), f.name
    assert Policy(mode=shipped.mode).scheduled_events == ()


# --- (f) small edges ----------------------------------------------------------------------------


def test_config_summary_pricer_fields_are_not_swapped() -> None:
    """R133: the `config` record's `pr` block maps each Policy field to its own short key (distinct values)."""
    p = dataclasses.replace(
        P, sigma_f_floor=0.011, u_age_rate_min=0.022, sigma_f_half_life_s=3333.0, adjustable_basis_u=Prob(0.033),
        one_source_u=Prob(0.044), u_weight_floor=0.0055, stale_deribit_s=101.0, stale_polymarket_s=102.0,
        stale_saucerswap_s=103.0, stale_chainlink_s=104.0, ewma_sigma0=0.61, ewma_half_life_s=1234.0, ewma_floor=0.04)
    s = config_summary(p)
    assert s["pr"] == {"sf": 0.011, "ar": 0.022, "hl": 3333.0, "ab": 0.033, "s1": 0.044, "wf": 0.0055}
    assert s["sw"] == {"deribit": 101.0, "polymarket": 102.0, "saucerswap": 103.0, "chainlink": 104.0}
    assert s["ewma"] == {"s0": 0.61, "hl": 1234.0, "fl": 0.04}


@pytest.mark.parametrize(("ch", "becomes"), [
    ("\x00", " "), ("\x01", " "), ("\x09", " "), ("\x0a", " "), ("\x1e", " "), ("\x1f", " "), ("\x7f", " "),
    ("\x20", " "), ("\x21", "!"), ("\x7e", "~"), ("\x80", "\x80"), (" ", " "), (" ", " "),
])
def test_control_character_edges(ch: str, becomes: str) -> None:
    """M2: exactly 0x00-0x1f and 0x7f become one space; the byte before 0x20, after 0x7e and 0x80 stay."""
    assert cut_encoded(f"a{ch}b", 120) == f"a{becomes}b"


def test_control_characters_count_as_one_byte_each() -> None:
    """A control character costs 1 byte after the space swap (not 6 as a json escape), so 120 of them fit."""
    assert cut_encoded("\x1f" * 120, 120) == " " * 120
    assert cut_encoded("\x1f" * 121, 120) == " " * 120


def test_state_record_why_uses_the_encoded_cut() -> None:
    """The `state` record's `why` is cut on its ENCODED form: 100 quotes (2 bytes each as json) keep 60."""
    change = StateChange(TradingState.ACTIVE, TradingState.HALTED, "reconcile_mismatch", "gate", '"' * 100, NOW)
    rec = decode(encode_record(change, "f" * 64, "uaid:paper:t", {})).fields
    why = rec["why"]
    assert isinstance(why, str) and why == '"' * 60
    assert len(json.dumps(why)) - 2 <= 120
    # a multi-byte detail is cut at a character boundary on its encoded bytes
    ch = StateChange(TradingState.ACTIVE, TradingState.HALTED, "reconcile_mismatch", "gate", "€" * 50, NOW)
    why2 = decode(encode_record(ch, "f" * 64, "uaid:paper:t", {})).fields["why"]
    assert why2 == "€" * 40  # 3 bytes each


def test_encode_fields_is_strictly_under_1024() -> None:
    """R6: 1023 bytes encode; 1024 raise (strictly smaller)."""
    from mercatrix.records import RecordTooLarge

    base = len(json.dumps({"k": "hold", "x": ""}, sort_keys=True, separators=(",", ":")).encode())
    assert len(encode_fields({"k": "hold", "x": "a" * (1023 - base)})) == 1023
    with pytest.raises(RecordTooLarge):
        encode_fields({"k": "hold", "x": "a" * (1024 - base)})


def test_is_fed_needs_the_polymarket_fed_reference() -> None:
    """R135: the Fed market is known by its Polymarket FED_SLUG reference, and only by that: the same slug on
    another venue, another Polymarket market, or a result with no reference is an ordinary market."""
    fed = view(fair(0.97, src=POLY_FED), (usable(POLY_FED, MatchClass.SAME),))
    assert [d.code for d in STRAT.decide(fed, SP)] == ["fed_side_unproven"]
    other_venue = RefKey("kalshi", FED_SLUG, None)
    other_market = RefKey("polymarket", "some-other-market", None)
    for key in (other_venue, other_market):
        v = view(fair(0.50, src=key), (usable(key, MatchClass.SAME),))
        assert "fed_side_unproven" not in [d.code for d in STRAT.decide(v, SP)], key
    no_ref = IdentityResult(MarketId("m-btc"), None, MatchClass.DIFFERENT, ("llm_fail",), None, None, None, None)
    assert strategy_mod._is_fed(view(None, (no_ref,))) is False
    assert strategy_mod._is_fed(view(None, (no_ref, usable(POLY_FED, MatchClass.SAME)))) is True


# --- merge check: encode-before-send meets as_sent (agent.tick) ---------------------------------


def _log_codes(tmp_path: Path) -> list[tuple[str, str | None]]:
    return [(r["k"], r.get("code")) for r in _records(tmp_path)[1:]]


def test_sent_record_keeps_its_extras_with_real_refs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     no_network: None) -> None:
    """The record of what went out is re-encoded with the SAME extras (ref, rj, rn, rh, rv, ri, t), real
    references from the pricer: a Quote that went out as a Hold still says which references priced it and what the
    review said."""
    sent = dataclasses.replace(_quote_decision(), kind=DecisionKind.HOLD, code="would_cross", reason="held",
                               quote=None)
    ag = _agent(tmp_path, monkeypatch, [_quote_decision()], _SpyEx({"quote": sent}))
    ag.tick(NOW)
    (rec,) = _records(tmp_path)[1:]
    assert (rec["k"], rec["code"]) == ("hold", "would_cross")
    assert rec["ref"] == [record_ref(walking_dated_key())]
    assert len(rec["rj"]) == 1 and rec["rj"][0].startswith("polymarket:")
    assert rec["rn"] == 2 and rec["src1"] is True and len(rec["rh"]) == 3
    assert rec["rv"] == {"v": "proceed", "c": "ok"}
    assert rec["ri"] == ag.ri and rec["t"] == "2026-12-05T12:00:00Z"


def test_last_decision_is_the_sent_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """`_last[market]` (the status row) equals the decision as SENT, not as decided."""
    sent = dataclasses.replace(_quote_decision(), kind=DecisionKind.HOLD, code="would_cross", reason="held",
                               quote=None)
    ag = _agent(tmp_path, monkeypatch, [_quote_decision()], _SpyEx({"quote": sent}))
    out = ag.tick(NOW)
    assert ag._last[WALKING_MARKET] == sent
    assert [d.code for d in out] == ["quote"]  # tick() returns the decided ones (noted, harmless)
    status = list(ag.store.events("status"))[-1].data["markets"][0]
    assert (status["last_kind"], status["last_code"]) == ("hold", "would_cross")


def test_unencodable_sent_record_falls_back_to_the_checked_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 no_network: None) -> None:
    """If the SENT decision cannot be re-encoded, the bytes checked before the send are written (a record is
    never lost) and they are the decided Decision's record."""
    bad_sent = dataclasses.replace(_quote_decision(), kind=DecisionKind.HOLD, code="would_cross",
                                   reason="bad \ud800 text", quote=None)
    ag = _agent(tmp_path, monkeypatch, [_quote_decision()], _SpyEx({"quote": bad_sent}))
    ag.tick(NOW)
    recs = _records(tmp_path)[1:]
    assert [(r["k"], r["code"]) for r in recs] == [("quote", "quote")]
    assert recs[0]["why"] == "F 40c" and recs[0]["rv"] == {"v": "proceed", "c": "ok"}


def test_two_decisions_keep_their_order_and_extras(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   no_network: None) -> None:
    """Two decisions of different record sizes in one tick: the log keeps the decision order, and each record
    keeps its OWN extras (the reviewed Quote has rv, the Hold has none), also after the Quote is re-encoded as
    sent."""
    big = dataclasses.replace(_quote_decision(), reason="y" * 110)
    sent = dataclasses.replace(_quote_decision(), kind=DecisionKind.HOLD, code="would_cross", reason="s", quote=None)
    small = _hold("hold_b", reason="b", fair=None)
    longer = _hold("hold_c", reason="z" * 119)
    ag = _agent(tmp_path, monkeypatch, [big, small, longer], _SpyEx({"quote": sent}))
    ag.tick(NOW)
    recs = _records(tmp_path)[1:]
    assert [(r["k"], r["code"]) for r in recs] == [("hold", "would_cross"), ("hold", "hold_b"), ("hold", "hold_c")]
    assert recs[0]["rv"] == {"v": "proceed", "c": "ok"} and "rv" not in recs[1] and "rv" not in recs[2]
    assert len(json.dumps(recs[0])) < len(json.dumps(recs[2]))  # the sizes differ: the order is not by size
    assert recs[1]["why"] == "b" and recs[2]["why"] == "z" * 119
    assert [d.code for d in (ag._last[WALKING_MARKET],)] == ["hold_c"]

