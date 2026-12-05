"""Veto review (ticket 10): R68 after the gate, first Quote only, cooldown; R69 fail closed; R70 re-check reads
the book and the feeds; R71 never on Pull, Reprice cancel or stop; R122 no key -> Hold with no call; the
agent-bucket spend rule with SDK retries. The Anthropic client is a fake (no key, no network)."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anthropic
import httpx
import pytest
from conftest import PAPER_POLICY
from hypothesis import given
from hypothesis import strategies as st
from identity_fakes import recorded
from veto_fakes import answer, client, resp, use_proceed_veto
from walking_feeds import use_recorded_feeds

from mercatrix import agent as agent_mod
from mercatrix import llm as llm_mod
from mercatrix import review as review_mod
from mercatrix.domain import (
    Book,
    BookOrder,
    Decision,
    DecisionKind,
    GateVerdict,
    IdentityResult,
    IntentId,
    MarketId,
    MarketView,
    MatchClass,
    Micros,
    Prob,
    QuotePair,
    RefKey,
    RefMarket,
    RefQuote,
    RefRequest,
    ReviewResult,
    Shares,
    StalenessProof,
    TakeOrder,
    Usd,
)
from mercatrix.feeds.hub import FeedHub
from mercatrix.hcslog import read_paper_log
from mercatrix.identity.rules import SpendMeter
from mercatrix.llm import (
    VETO_MAX_RETRIES,
    AnthropicVetoReviewer,
    NoKeyVetoReviewer,
    make_veto_llm,
    veto_worst_case_usd,
)
from mercatrix.policy import Policy, load_policy
from mercatrix.pricer import PriceBook, fair_price
from mercatrix.review import Reviewer, recheck
from mercatrix.risk import RiskGate
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.store import SqliteStore
from mercatrix.walking_path import WALKING_MARKET

P, _ = load_policy(str(PAPER_POLICY))
NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
M = MarketId("m-btc")
KEY = RefKey("deribit", "BTC-18DEC26-60000-C", "60000")


def quote_d(market: MarketId = M, fair: float = 0.40, delta: float = 0.04) -> Decision:
    return Decision(market, DecisionKind.QUOTE, "quote", "F 40c", None, MatchClass.ADJUSTABLE, Prob(fair),
                    Prob(0.02), Prob(delta), QuotePair(Micros(360_000), Micros(440_000), Usd(1.0)), None)


def take_d(market: MarketId = M, target: str = "seed-52", price: int = 520_000, fair: float = 0.20) -> Decision:
    proof = StalenessProof(NOW - timedelta(minutes=30), "first_seen", timedelta(minutes=30), Prob(0.52), Prob(fair),
                           Micros(price), "proven", Usd(1.28))
    take = TakeOrder(IntentId(target), "BUY_NO", Micros(1_000_000 - price), Usd(1.0), proof)
    return Decision(market, DecisionKind.TAKE, "take", "stale seed bid", None, MatchClass.ADJUSTABLE, Prob(fair),
                    Prob(0.02), Prob(0.04), None, take)


def kind_d(kind: DecisionKind, phase: str | None = None) -> Decision:
    return dataclasses.replace(quote_d(), kind=kind, quote=None, reprice_phase=phase,  # type: ignore[arg-type]
                               reprice_id=IntentId("i-a") if phase else None)


def store(tmp_path: Path) -> SqliteStore:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return SqliteStore(str(tmp_path / "s.db"))


def reviewer(tmp_path: Path, *replies: Any, retries_taken: int = 0, cap: float = 4.0) -> tuple[Reviewer, Any]:
    c, msgs = client(*replies, retries_taken=retries_taken)
    p = dataclasses.replace(P, llm_cap_agent_usd=Usd(cap))
    return Reviewer(p, AnthropicVetoReviewer(c), store(tmp_path)), msgs


PROCEED = resp("end_turn", answer("proceed", "ok"))
HOLD = resp("end_turn", answer("hold", "price_suspect", "F far from the book"))
CTX: dict[str, object] = {"fired": [], "state": "ACTIVE", "cause": None}


# --- R68: after the gate; Take and first Quote; cooldown ----------------------------------------------------


def _rt(tmp_path: Path) -> RuntimeConfig:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )


def _records(tmp_path: Path) -> list[dict[str, Any]]:
    return [r for _, rec in read_paper_log(str(tmp_path / "r.jsonl")) if (r := json.loads(rec))["k"] != "identity"]  # identity: ticket 5


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gate: type[RiskGate], order: list[str]) -> Any:
    use_recorded_feeds(monkeypatch)
    msgs = use_proceed_veto(monkeypatch)
    msgs.on_call = lambda: order.append("veto")
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    ag.risk = gate(ag.policy, ag.store)
    ag.risk.order = order  # type: ignore[attr-defined]
    ag.startup()
    return ag, msgs


class ApproveAll(RiskGate):
    order: list[str]

    def check(self, decisions: Sequence[Decision], *a: object, **k: object) -> GateVerdict:
        self.order.append("gate")
        return GateVerdict(approved=tuple(decisions), fired=("inventory_ok",))


class DropAll(RiskGate):
    order: list[str]

    def check(self, decisions: Sequence[Decision], *a: object, **k: object) -> GateVerdict:
        self.order.append("gate")
        return GateVerdict(approved=(), fired=("capital_cap",))


def test_veto_after_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R68: the veto sees the gate result, runs after the gate, and never reviews an order the gate drops."""
    order: list[str] = []
    ag, msgs = _agent(tmp_path / "a", monkeypatch, ApproveAll, order)
    out = ag.tick(NOW)
    assert order == ["gate", "veto"]
    assert [d.kind for d in out] == [DecisionKind.QUOTE]
    sent = msgs.calls[0]["messages"][0]["content"]
    assert "inventory_ok" in sent and WALKING_MARKET in sent  # the gate result and the market are in the input
    rec = next(r for r in _records(tmp_path / "a") if r["k"] != "config")
    assert rec["m"] == WALKING_MARKET and rec["rv"] == {"v": "proceed", "c": "ok"}
    # sent as decided once the executor's stop check is real (4a); until then the executor holds every place
    assert (rec["k"], rec["code"]) in (("quote", "quote"), ("hold", "stop_requested"))
    assert [e.data["verdict"] for e in ag.store.events("review")] == ["proceed"]

    monkeypatch.undo()
    order2: list[str] = []
    ag2, msgs2 = _agent(tmp_path / "b", monkeypatch, DropAll, order2)
    ag2.tick(NOW)
    assert order2 == ["gate"] and msgs2.calls == []  # the dropped Quote is never reviewed
    assert list(ag2.store.events("review")) == []


def test_veto_on_first_quote_only(tmp_path: Path) -> None:
    """R68: every Take, and the first Quote of each market; 'first Quote reviewed' is set only on proceed."""
    rv, msgs = reviewer(tmp_path, HOLD, PROCEED)
    assert rv.needs_review(quote_d(), NOW)
    assert rv.review(quote_d(), CTX, NOW).verdict == "hold"
    assert rv.needs_review(quote_d(), NOW)  # a hold does not count as reviewed
    later = NOW + P.review_cooldown
    assert rv.review(quote_d(), CTX, later).verdict == "proceed"
    assert not rv.needs_review(quote_d(), later)  # the first Quote of M is reviewed
    assert rv.needs_review(quote_d(MarketId("m-other")), later)  # per market
    assert rv.needs_review(take_d(), later)  # every Take
    assert len(msgs.calls) == 2


def test_review_cooldown(tmp_path: Path) -> None:
    """R68: a hold starts a 10 min cooldown for that market: no new LLM call, Hold code review_cooldown. It
    survives a restart (the `review` Store events)."""
    rv, msgs = reviewer(tmp_path, HOLD, PROCEED)
    first = rv.review(take_d(), CTX, NOW)
    assert (first.verdict, first.code) == ("hold", "price_suspect") and first.cost_usd > 0
    for dt in (timedelta(seconds=10), timedelta(minutes=9, seconds=59)):
        r = rv.review(quote_d(), CTX, NOW + dt)
        assert (r.verdict, r.code, r.cost_usd) == ("hold", "review_cooldown", 0.0)
    assert rv.in_cooldown(M, NOW + timedelta(minutes=5)) and not rv.in_cooldown(MarketId("x"), NOW)
    assert len(msgs.calls) == 1  # no new LLM call in the cooldown
    restarted = Reviewer(rv.policy, rv.llm, rv.store)
    assert restarted.in_cooldown(M, NOW + timedelta(minutes=5))
    assert restarted.review(quote_d(), CTX, NOW + timedelta(minutes=5)).code == "review_cooldown"
    assert len(msgs.calls) == 1
    assert rv.review(quote_d(), CTX, NOW + timedelta(minutes=10)).verdict == "proceed"  # cooldown over
    assert len(msgs.calls) == 2
    ev = [e.data for e in rv.store.events("review")]
    assert [(e["market"], e["verdict"], e["code"]) for e in ev] == [(M, "hold", "price_suspect"),
                                                                     (M, "proceed", "ok")]


# --- R69: fail closed --------------------------------------------------------------------------------------


TIMEOUT = anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.invalid"))


@pytest.mark.parametrize(
    ("reply", "code", "paid"),
    [
        (TIMEOUT, "veto_timeout", True),  # no usage: charged at the worst case
        (anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.invalid")), "veto_error", True),
        (resp("end_turn", "not json"), "veto_schema", True),
        (resp("end_turn", answer("proceed", "price_suspect")), "veto_schema", True),  # proceed must say ok
        (resp("end_turn", answer("hold", "ok")), "veto_schema", True),  # a hold must name a reason code
        (resp("end_turn", answer("proceed", "launch_order")), "veto_schema", True),  # not a known code
        (resp("end_turn", json.dumps({"verdict": "place", "code": "ok", "reason": "x"})), "veto_schema", True),
        (resp("refusal", ""), "veto_refusal", True),
        (resp("max_tokens", answer()[:20]), "veto_stop", True),
    ],
)
def test_veto_fails_closed(tmp_path: Path, reply: Any, code: str, paid: bool) -> None:
    """R69: timeout, schema failure, refusal or any other failure -> hold (charged); never an exception."""
    rv, msgs = reviewer(tmp_path, reply)
    r = rv.review(quote_d(), CTX, NOW)
    assert (r.verdict, r.code) == ("hold", code)
    assert (r.cost_usd > 0) == paid and rv.spend.spent() == pytest.approx(r.cost_usd)
    assert len(msgs.calls) == 1


def test_veto_cap_holds_without_call(tmp_path: Path) -> None:
    """R69: spend cap -> hold. The pre-call check uses the worst case of THIS prompt (never under-counted)."""
    worst = veto_worst_case_usd(quote_d(), CTX)
    rv, msgs = reviewer(tmp_path, PROCEED, cap=float(worst) * 0.99)
    r = rv.review(quote_d(), CTX, NOW)
    assert (r.verdict, r.code, r.cost_usd) == ("hold", "llm_cap", 0.0) and msgs.calls == []
    assert rv.in_cooldown(M, NOW)  # a cap hold is a hold: cooldown, no call each tick
    rv2, msgs2 = reviewer(tmp_path / "x", PROCEED, cap=float(worst))
    assert rv2.review(quote_d(), CTX, NOW).verdict == "proceed" and len(msgs2.calls) == 1


def test_veto_timeout_is_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R69: the 20 s timeout comes from Policy.veto_timeout_s; no SDK retry may stretch the review past it."""
    seen: dict[str, Any] = {}

    def fake_client(**kw: Any) -> Any:
        seen.update(kw)
        return client(PROCEED)[0]

    monkeypatch.setattr(anthropic, "Anthropic", fake_client)
    v = make_veto_llm(dataclasses.replace(P, veto_timeout_s=17.5), Secrets(role="agent", anthropic_api_key="test-x"),
                      store(tmp_path))
    assert type(v) is AnthropicVetoReviewer
    assert seen["timeout"] == 17.5 and seen["max_retries"] == VETO_MAX_RETRIES == 0
    v.review(quote_d(), CTX)
    kw = v.client.messages.calls[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["output_config"]["format"]["type"] == "json_schema"


@given(
    kind=st.sampled_from([DecisionKind.QUOTE, DecisionKind.TAKE]),
    stop=st.sampled_from(["end_turn", "max_tokens", "refusal", "stop_sequence", "pause_turn"]),
    verdict=st.sampled_from(["proceed", "hold", "place", "buy", "", "PROCEED"]),
    code=st.sampled_from(["ok", "price_suspect", "rules_mismatch", "edge_implausible", "data_conflict",
                          "other_risk", "widen", "buy_more", ""]),
    garbage=st.one_of(st.none(), st.text(max_size=40)),
)
def test_veto_can_only_hold(kind: DecisionKind, stop: str, verdict: str, code: str, garbage: str | None) -> None:
    """ADR 0006, R69: whatever the model says, the result is proceed or hold, and proceed only for a clean
    end_turn answer {proceed, ok}. The adapter never returns order fields."""
    text = garbage if garbage is not None else json.dumps({"verdict": verdict, "code": code, "reason": "r"})
    c, _ = client(resp(stop, text))
    d = quote_d() if kind == DecisionKind.QUOTE else take_d()
    r = AnthropicVetoReviewer(c).review(d, CTX)
    assert r.verdict in ("proceed", "hold")
    clean = garbage is None and stop == "end_turn" and verdict == "proceed" and code == "ok"
    assert (r.verdict == "proceed") == clean
    assert r.cost_usd > 0


# --- spend: usage, retries, worst case ---------------------------------------------------------------------


def test_veto_spend_from_usage_and_retries(tmp_path: Path) -> None:
    """Spend comes from response usage (thinking tokens are inside output_tokens). An SDK retry before the
    answer is charged at the per-attempt worst case, since its usage is unknown; a failed call is charged at
    (1 + max_retries) x the per-attempt worst case."""
    d = quote_d()
    one = llm_mod.veto_attempt_worst_usd(d, CTX)
    rv, _ = reviewer(tmp_path, resp("end_turn", answer(), tin=1234, tout=56), retries_taken=0)
    assert rv.review(d, CTX, NOW).cost_usd == pytest.approx(1234 * llm_mod.PRICE_IN + 56 * llm_mod.PRICE_OUT)
    c, _ = client(resp("end_turn", answer(), tin=1234, tout=56), retries_taken=2)
    r = AnthropicVetoReviewer(c, max_retries=2).review(d, CTX)
    assert r.cost_usd == pytest.approx(1234 * llm_mod.PRICE_IN + 56 * llm_mod.PRICE_OUT + 2 * one)
    c2, _ = client(TIMEOUT)
    assert AnthropicVetoReviewer(c2, max_retries=2).review(d, CTX).cost_usd == pytest.approx(3 * one)
    assert veto_worst_case_usd(d, CTX) == pytest.approx((1 + VETO_MAX_RETRIES) * one)


def test_rule_read_retry_charged_to_agent_bucket(tmp_path: Path) -> None:
    """The same rule for the RuleReader (ticket 8 adapter, SDK max_retries 2): a retried successful read pays
    usage + one per-attempt worst case per retry; a failed read pays all three attempts at the worst case, and
    the pre-call cap check uses that bound."""
    from identity_fakes import READS

    from mercatrix.identity.rules import RuleBook

    good = json.dumps(READS["meta"]["prism_btc_dec16"]["read"])
    one = llm_mod.attempt_worst_usd("t", "text", {})
    c, _ = client(resp("end_turn", good, tin=2000, tout=300), retries_taken=1)
    _, cost, _ = llm_mod.AnthropicRuleReader(c).read("t", "text", {})
    assert cost == pytest.approx(2000 * llm_mod.PRICE_IN + 300 * llm_mod.PRICE_OUT + one)
    c2, _ = client(TIMEOUT)
    _, cost2, stop = llm_mod.AnthropicRuleReader(c2).read("t", "text", {})
    assert stop == "error:APITimeoutError" and cost2 == pytest.approx((1 + llm_mod.MAX_RETRIES) * one)
    assert llm_mod.worst_case_usd("t", "text", {}) == pytest.approx(cost2)
    s = store(tmp_path)
    meter = SpendMeter(s, "agent", Usd(4.0))
    RuleBook(llm_mod.AnthropicRuleReader(client(TIMEOUT)[0]), meter, s, False).get_or_read(
        "t", "text", {}, "prism", MarketId("m"))
    assert meter.spent() == pytest.approx(cost2)  # the agent bucket holds every attempt
    tight = SpendMeter(s, "agent", Usd(float(cost2) + 0.99 * float(llm_mod.worst_case_usd("t2", "text2", {}))))
    res = RuleBook(llm_mod.AnthropicRuleReader(client(resp("end_turn", good))[0]), tight, s, False).get_or_read(
        "t2", "text2", {}, "prism", MarketId("m"))
    assert res.problems[0] == "llm_cap"


@given(tin=st.integers(0, 10_000), tout=st.integers(0, llm_mod.VETO_MAX_TOKENS), retries=st.integers(0, 2))
def test_veto_charge_bounds(tin: int, tout: int, retries: int) -> None:
    """Money: a charge is never below the usage cost, and a successful call never costs more than the failed-call
    charge when its input stays inside the prompt bound (the cap check is never too low)."""
    d = take_d()
    bound = llm_mod.veto_input_token_bound(d, CTX)
    tin = min(tin, bound)
    c, _ = client(resp("end_turn", answer(), tin=tin, tout=tout), retries_taken=retries)
    r = AnthropicVetoReviewer(c, max_retries=2).review(d, CTX)
    usage = tin * llm_mod.PRICE_IN + tout * llm_mod.PRICE_OUT
    assert r.cost_usd >= usage - 1e-12
    failed = AnthropicVetoReviewer(client(TIMEOUT)[0], max_retries=2).review(d, CTX).cost_usd
    assert r.cost_usd <= failed + 1e-12


# --- R70: re-check after review ----------------------------------------------------------------------------


class MovingFeed:
    """A Deribit-shaped ReferenceFeed whose price moves when the test says so."""

    venue = "deribit"

    def __init__(self, prob: float) -> None:
        self.prob = prob
        self.fail = False
        self.refreshes = 0

    def refresh(self) -> None:
        from mercatrix.feeds.hub import FeedError

        self.refreshes += 1
        if self.fail:
            raise FeedError("down")

    def markets(self) -> Sequence[RefMarket]:
        return []

    def quote(self, req: RefRequest) -> RefQuote:
        return RefQuote(req.key, Prob(self.prob), Usd(500.0), NOW, None, "local")


class BookRead:
    def __init__(self, orders: Sequence[BookOrder] = ()) -> None:
        self.orders = tuple(orders)
        self.reads = 0

    def get_book(self, market: MarketId) -> Book:
        self.reads += 1
        return Book(market, self.orders, NOW)


def _ids() -> list[IdentityResult]:
    return [IdentityResult(M, KEY, MatchClass.ADJUSTABLE, ("basis",), recorded("prism_btc_dec16", "meta"), None,
                           None, None)]


def _setup(prob: float = 0.40) -> tuple[MovingFeed, FeedHub, PriceBook, float]:
    from mercatrix.identity.check import ref_requests

    feed = MovingFeed(prob)
    hub = FeedHub([feed])  # type: ignore[list-item]
    hub.poll(ref_requests(_ids()))
    prices = PriceBook()
    q = hub.latest(KEY)
    assert q is not None
    f = fair_price(M, _ids(), [q], None, NOW, P)
    assert f is not None
    prices.update(f)
    return feed, hub, prices, f.fair


def test_recheck_reads_feeds() -> None:
    """R70: after proceed, re-read the book AND the feeds and recompute F. A feed move of 8c during the review
    (more than delta/2) -> Hold stale_after_review; a small move sends the Decision unchanged."""
    feed, hub, prices, f0 = _setup()
    d = quote_d(fair=f0, delta=0.04)
    read = BookRead()
    assert recheck(d, read, hub, _ids(), prices, P, NOW) is d  # nothing moved
    assert read.reads == 1 and feed.refreshes == 2  # the book and the feed were read again
    feed.prob = f0 + 0.01  # 1c, inside delta/2 = 2c
    assert recheck(d, read, hub, _ids(), prices, P, NOW) is d
    feed.prob = f0 + 0.08  # 8c during the review
    out = recheck(d, read, hub, _ids(), prices, P, NOW)
    assert (out.kind, out.code, out.quote, out.take) == (DecisionKind.HOLD, "stale_after_review", None, None)
    assert out.market == M and out.reprice_phase is None


def test_recheck_take_target_must_still_be_there() -> None:
    """R70: a Take is sent only if the target order is still in the book at the same price."""
    _, hub, prices, f0 = _setup(0.20)
    d = take_d(fair=f0)
    target = BookOrder(IntentId("seed-52"), "0.0.9", "BUY_YES", Micros(520_000), Shares(4_000_000), Shares(0),
                       Shares(4_000_000), None)
    assert recheck(d, BookRead([target]), hub, _ids(), prices, P, NOW) is d
    for book in ([], [dataclasses.replace(target, price=Micros(510_000))],
                 [dataclasses.replace(target, remaining=Shares(0))]):
        out = recheck(d, BookRead(book), hub, _ids(), prices, P, NOW)
        assert (out.kind, out.code, out.take) == (DecisionKind.HOLD, "stale_after_review", None)


def test_recheck_fails_closed() -> None:
    """R70: a failed feed read, no F, a failed book read, or a Decision with no F or delta -> Hold."""
    feed, hub, prices, f0 = _setup()
    d = quote_d(fair=f0)
    feed.fail = True
    assert recheck(d, BookRead(), hub, _ids(), prices, P, NOW).code == "stale_after_review"
    feed.fail = False

    class Down:
        def get_book(self, market: MarketId) -> Book:
            raise httpx.ConnectError("down")

    assert recheck(d, Down(), hub, _ids(), prices, P, NOW).code == "stale_after_review"  # type: ignore[arg-type]
    assert recheck(d, BookRead(), hub, [], prices, P, NOW).code == "stale_after_review"  # no F
    for bad in (dataclasses.replace(d, fair=None), dataclasses.replace(d, delta=None)):
        assert recheck(bad, BookRead(), hub, _ids(), prices, P, NOW).code == "stale_after_review"


@given(move=st.floats(-0.5, 0.5, allow_nan=False), delta=st.floats(0.0, 0.2, allow_nan=False))
def test_recheck_only_passes_or_holds(move: float, delta: float) -> None:
    """ADR 0006: the re-check returns the Decision unchanged or a Hold with no order fields; it never creates,
    enlarges or reprices. It holds exactly when F moved past delta/2."""
    feed, hub, prices, f0 = _setup()
    d = quote_d(fair=f0, delta=delta)
    feed.prob = min(max(f0 + move, 0.0), 1.0)
    out = recheck(d, BookRead(), hub, _ids(), prices, P, NOW)
    assert out is d or (out.kind == DecisionKind.HOLD and out.quote is None and out.take is None)
    new = fair_price(M, _ids(), [hub.latest(KEY)], prices.latest(M), NOW, P)  # type: ignore[list-item]
    if new is not None and out is d:
        assert abs(new.fair - f0) <= delta / 2 + 1e-12


# --- R71: never on Pull, Reprice cancel or stop -------------------------------------------------------------


def test_pull_path_never_calls_veto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R71: a Pull, a Reprice (cancel or place), a Hold/Refuse with cancels: no veto call, no `rv`."""
    rv, msgs = reviewer(tmp_path)
    for d in (kind_d(DecisionKind.PULL), kind_d(DecisionKind.REPRICE, "cancel"),
              kind_d(DecisionKind.HOLD, "cancel"), kind_d(DecisionKind.REFUSE, "cancel"), kind_d(DecisionKind.HOLD)):
        assert not rv.needs_review(d, NOW)
        with pytest.raises(ValueError):
            rv.review(d, CTX, NOW)
    assert msgs.calls == []

    class PullAll:
        def decide(self, v: MarketView, p: Policy) -> list[Decision]:
            return [dataclasses.replace(kind_d(DecisionKind.PULL), market=v.market.market)]

    monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: PullAll())
    order: list[str] = []
    ag, msgs2 = _agent(tmp_path / "a", monkeypatch, ApproveAll, order)
    out = ag.tick(NOW)
    assert [d.kind for d in out] == [DecisionKind.PULL] and msgs2.calls == []
    rec = next(r for r in _records(tmp_path / "a") if r["k"] != "config")
    assert rec["k"] == "pull" and "rv" not in rec


# --- R122: no key -> Hold with no LLM call -----------------------------------------------------------------


def test_veto_no_key_holds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """R122: with no ANTHROPIC_API_KEY the veto review gives a fail-closed Hold, and no client is built."""

    def boom(*a: object, **k: object) -> None:
        raise AssertionError("no client without a key")

    monkeypatch.setattr(anthropic, "Anthropic", boom)
    v = make_veto_llm(P, Secrets(role="agent"), store(tmp_path))
    assert isinstance(v, NoKeyVetoReviewer)
    assert v.review(quote_d(), CTX) == ReviewResult("hold", "no_llm_key", Usd(0.0))

    use_recorded_feeds(monkeypatch)
    ag = agent_mod.build(_rt(tmp_path / "a"), Secrets(role="agent"))
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.risk.order = []
    ag.startup()
    out = ag.tick(NOW)
    assert [(d.kind, d.code) for d in out] == [(DecisionKind.HOLD, "veto_hold")]
    rec = next(r for r in _records(tmp_path / "a") if r["k"] != "config")
    assert rec["k"] == "hold" and rec["rv"] == {"v": "hold", "c": "no_llm_key"}
    ev = [e.data for e in ag.store.events("review")]
    assert [(e["verdict"], e["code"], e["usd"]) for e in ev] == [("hold", "no_llm_key", 0.0)]  # no call, no spend


def test_review_real_not_stub() -> None:
    assert not hasattr(review_mod, "STUB") and not hasattr(llm_mod, "STUB")
    assert not hasattr(llm_mod, "StubVetoReviewer")


# --- R72: the veto test set (B9 paid run is the builder's) -------------------------------------------------

VETO_SET = Path(__file__).parent / "fixtures" / "veto" / "veto_set.json"


def test_veto_set_ready_for_b9(tmp_path: Path) -> None:
    """R72: about 10 hand-made records, half where Hold is correct; the worst case of the whole run stays under
    USD 0.20; the scorer charges the agent bucket. Here with a fake client; the paid run is B9 (builder)."""
    from mercatrix.records import encode

    cases = review_mod.load_veto_set(VETO_SET)
    assert len(cases) == 10 and sum(c.expect == "hold" for c in cases) == 5
    assert {c.decision.kind for c in cases} == {DecisionKind.QUOTE, DecisionKind.TAKE}
    for c in cases:
        assert len(encode(c.decision, "f" * 64, "uaid:paper:t", {"t": NOW, "rv": {"v": "hold", "c": "x"}})) < 1024
    worst = sum(float(veto_worst_case_usd(c.decision, c.gate)) for c in cases)
    assert worst < 0.20

    def run(replies: list[Any], budget: float = 0.20) -> tuple[review_mod.VetoScore, Any, SpendMeter]:
        c, msgs = client(*replies)
        meter = SpendMeter(SqliteStore(str(tmp_path / f"{len(list(tmp_path.iterdir()))}.db")), "agent", Usd(4.0))
        return review_mod.score_veto_set(cases, AnthropicVetoReviewer(c), meter, Usd(budget)), msgs, meter

    right = [resp("end_turn", answer() if c.expect == "proceed" else answer("hold", "other_risk")) for c in cases]
    score, msgs, meter = run(right)
    assert (score.correct, score.total, score.false_proceed, score.false_hold) == (10, 10, 0, 0)
    assert len(msgs.calls) == 10 and meter.spent() == pytest.approx(score.spent) and score.spent > 0
    yes_man, _, _ = run([resp("end_turn", answer())])  # a model that always proceeds
    assert (yes_man.correct, yes_man.false_proceed, yes_man.false_hold) == (5, 5, 0)
    with pytest.raises(ValueError, match="budget"):
        run([resp("end_turn", answer())], budget=worst * 0.5)


def _veto_script(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Loads scripts/veto_test.py without writing a .pyc into scripts/ (test_hooks scans every file there)."""
    import importlib.util
    import sys

    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec = importlib.util.spec_from_file_location("veto_test", Path(__file__).parent.parent / "scripts" / "veto_test.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_veto_test_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                          no_network: None) -> None:
    """B9 runner: no key -> stops before any call; with a key (fake client here) it scores the set and charges the
    agent bucket of the given Store."""
    script = _veto_script(monkeypatch)
    db = str(tmp_path / "agent.db")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def boom(**kw: object) -> None:
        raise AssertionError("no client without a key")

    monkeypatch.setattr(anthropic, "Anthropic", boom)
    assert script.main(["--store", db]) == 2
    cases = review_mod.load_veto_set(VETO_SET)
    c, msgs = client(*[resp("end_turn", answer() if k.expect == "proceed" else answer("hold", "other_risk"))
                       for k in cases])
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: c)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    assert script.main(["--store", db]) == 0
    out = capsys.readouterr().out
    assert "veto score 10/10; false proceed 0; false hold 0" in out and len(msgs.calls) == 10
    assert SpendMeter(SqliteStore(db), "agent", Usd(4.0)).spent() > 0
    assert script.main(["--store", db, "--budget", "0.01"]) == 2 and len(msgs.calls) == 10  # over budget: no call


# --- gate 10 fix round 1 -----------------------------------------------------------------------------------


class _Port:
    """A VetoReviewer port double (not the Anthropic adapter)."""

    def __init__(self, out: ReviewResult | BaseException) -> None:
        self.out = out
        self.calls = 0

    def review(self, d: Decision, gate_context: dict[str, object]) -> ReviewResult:
        self.calls += 1
        if isinstance(self.out, BaseException):
            raise self.out
        return self.out


def test_port_exception_holds_charged_with_cooldown(tmp_path: Path) -> None:
    """R69 (gate M2): a port whose review() raises gives hold veto_error, charged at the worst case (the call may
    have been billed), and starts the cooldown."""
    port = _Port(RuntimeError("boom"))
    rv = Reviewer(P, port, store(tmp_path))  # type: ignore[arg-type]
    r = rv.review(quote_d(), CTX, NOW)
    assert (r.verdict, r.code) == ("hold", "veto_error") and r.cost_usd > 0
    assert r.cost_usd == pytest.approx(veto_worst_case_usd(quote_d(), CTX)) == pytest.approx(rv.spend.spent())
    assert rv.in_cooldown(M, NOW + timedelta(minutes=1))
    assert rv.review(quote_d(), CTX, NOW + timedelta(minutes=1)).code == "review_cooldown" and port.calls == 1


def test_unnormalised_verdict_holds(tmp_path: Path) -> None:
    """R69 (gate M2b): a port that returns verdict "PROCEED" (not the literal "proceed") gives hold veto_error, keeps
    its cost, and starts the cooldown."""
    port = _Port(ReviewResult("PROCEED", "ok", Usd(0.003)))  # type: ignore[arg-type]
    rv = Reviewer(P, port, store(tmp_path))  # type: ignore[arg-type]
    r = rv.review(quote_d(), CTX, NOW)
    assert (r.verdict, r.code, r.cost_usd) == ("hold", "veto_error", 0.003)
    assert rv.spend.spent() == pytest.approx(0.003) and rv.in_cooldown(M, NOW)
    assert rv.needs_review(quote_d(), NOW)  # not counted as the first Quote reviewed


def _sdk_requests(monkeypatch: pytest.MonkeyPatch, status: int, headers: dict[str, str] | None = None
                  ) -> list[Any]:
    """The REAL anthropic SDK (2.17, on httpx2) over a MockTransport: each attempt is one request. No network."""
    import httpx2

    seen: list[Any] = []

    def handler(req: Any) -> Any:
        seen.append(req)
        return httpx2.Response(status, headers=headers or {},
                               json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}})

    monkeypatch.setattr(llm_mod, "_http_client", lambda: httpx2.Client(transport=httpx2.MockTransport(handler)))
    return seen


@pytest.mark.parametrize("status", [529, 500, 429])
def test_veto_api_error_one_request_real_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int,
                                            no_network: None) -> None:
    """R69 through the real SDK retry loop: the veto client sends exactly 1 request on 529, 500 or 429 (no SDK
    retry) and the review holds, charged at the worst case."""
    seen = _sdk_requests(monkeypatch, status)
    monkeypatch.setattr("time.sleep", lambda s: None)
    s = store(tmp_path)
    rv = Reviewer(P, make_veto_llm(P, Secrets(role="agent", anthropic_api_key="test-x"), s), s)
    r = rv.review(quote_d(), CTX, NOW)
    assert (r.verdict, r.code) == ("hold", "veto_error") and len(seen) == 1
    assert r.cost_usd == pytest.approx(veto_worst_case_usd(quote_d(), CTX))


def test_rule_read_retries_three_requests_real_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  no_network: None) -> None:
    """Control: the rule reader (SDK max_retries 2) sends 3 requests on 529 and pays all 3 at the worst case."""
    seen = _sdk_requests(monkeypatch, 529)
    monkeypatch.setattr("time.sleep", lambda s: None)
    r = llm_mod.make_rule_reader(P, Secrets(role="agent", anthropic_api_key="test-x"))
    read, cost, stop = r.read("t", "text", {})
    assert read is None and len(seen) == 3 and stop == "error:OverloadedError"
    assert cost == pytest.approx(llm_mod.worst_case_usd("t", "text", {}))


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class _SlowStream:
    """A server that never answers: each read waits its whole timeout, then times out."""

    def __init__(self, clock: _Clock, log: list[tuple[str, float | None]]) -> None:
        self.clock, self.log = clock, log

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        import httpcore2

        self.log.append(("read", timeout))
        self.clock.t += timeout if timeout is not None else 1e9
        raise httpcore2.ReadTimeout("slow read")

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.log.append(("write", timeout))

    def close(self) -> None:
        pass

    def start_tls(self, ssl_context: Any, server_hostname: str | None = None, timeout: float | None = None) -> Any:
        self.log.append(("tls", timeout))
        return self

    def get_extra_info(self, info: str) -> Any:
        return None


class _SlowConnect:
    """A network backend whose connect takes 18 s (inside its 20 s connect timeout)."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.log: list[tuple[str, float | None]] = []

    def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                    socket_options: Any = None) -> Any:
        self.log.append(("connect", timeout))
        self.clock.t += 18.0
        return _SlowStream(self.clock, self.log)

    def sleep(self, seconds: float) -> None:
        self.clock.t += seconds


def _slow_network(monkeypatch: pytest.MonkeyPatch) -> tuple[_Clock, _SlowConnect]:
    clock = _Clock()
    inner = _SlowConnect(clock)
    monkeypatch.setattr(llm_mod, "_clock", clock)
    monkeypatch.setattr(llm_mod, "_http_client", lambda: llm_mod.deadline_http_client(inner))  # type: ignore[arg-type]
    monkeypatch.setattr("time.sleep", lambda s: setattr(clock, "t", clock.t + s))
    return clock, inner


def test_llm_total_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Q-10-4 A: ONE total deadline per LLM call. A slow connect (18 s) plus a slow read gives a hold at about 20 s
    (the read gets only the 2 s left), not 38 s (20 s per phase). Same for the RuleReader, over all its SDK
    attempts. Fake clock: no real wait."""
    clock, inner = _slow_network(monkeypatch)
    s = store(tmp_path)
    rv = Reviewer(P, make_veto_llm(P, Secrets(role="agent", anthropic_api_key="test-x"), s), s)
    t0 = clock.t
    r = rv.review(quote_d(), CTX, NOW)
    assert (r.verdict, r.code) == ("hold", "veto_timeout")
    assert clock.t - t0 == pytest.approx(P.veto_timeout_s)  # 18 s connect + 2 s read, not 18 + 20
    assert ("read", pytest.approx(2.0)) in inner.log
    assert rv.spend.spent() == pytest.approx(veto_worst_case_usd(quote_d(), CTX))  # reserved bound, charged

    clock2, _ = _slow_network(monkeypatch)
    reader = llm_mod.make_rule_reader(P, Secrets(role="agent", anthropic_api_key="test-x"))
    t1 = clock2.t
    read, cost, stop = reader.read("t", "text", {})
    assert read is None and stop == "error:APITimeoutError"
    assert clock2.t - t1 <= llm_mod.READ_TIMEOUT_S + 1e-6  # retries and their sleeps stay inside the one deadline
    assert cost == pytest.approx(llm_mod.worst_case_usd("t", "text", {}))


def test_retry_after_sleep_capped_by_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              no_network: None) -> None:
    """Q-10-4 A: a 429 with retry-after 60 s cannot hold a rule read past its total deadline: the SDK's sleep
    before a retry is cut to the time left."""
    clock = _Clock()
    monkeypatch.setattr(llm_mod, "_clock", clock)
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        clock.t += s

    monkeypatch.setattr("time.sleep", sleep)
    _sdk_requests(monkeypatch, 429, {"retry-after": "60"})
    t0 = clock.t
    read, _, _ = llm_mod.make_rule_reader(P, Secrets(role="agent", anthropic_api_key="test-x")).read("t", "x", {})
    assert read is None and sleeps and clock.t - t0 <= llm_mod.READ_TIMEOUT_S + 1e-6


# --- Q-10-5 A / Q-10-6 A: the first PLACEMENT of any kind is reviewed -------------------------------------------


def place_d(market: MarketId = M) -> Decision:
    return dataclasses.replace(quote_d(market), kind=DecisionKind.REPRICE, code="reprice_place",
                               reprice_id=IntentId("i-a"), reprice_phase="place")


def cancel_d(market: MarketId = M) -> Decision:
    return dataclasses.replace(quote_d(market), kind=DecisionKind.REPRICE, code="reprice_cancel", quote=None,
                               reprice_id=IntentId("i-a"), reprice_phase="cancel")


class _Script:
    """A strategy that returns fixed decisions for the walking market."""

    def __init__(self, *ds: Decision) -> None:
        self.ds = ds

    def decide(self, v: MarketView, p: Policy) -> list[Decision]:
        return [dataclasses.replace(d, market=v.market.market) for d in self.ds]


def test_first_reprice_place_after_restart_reviewed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   no_network: None) -> None:
    """Q-10-5 A: R68 reviews the first PLACEMENT of any kind (a Quote or a Reprice place) per market per run. After a
    restart the first placement is a Reprice place (the cancel-all left a `ready` market): it is reviewed. The cancel
    phase never is (R71)."""
    rv, msgs = reviewer(tmp_path / "u", PROCEED)
    assert rv.needs_review(place_d(), NOW) and not rv.needs_review(cancel_d(), NOW)
    with pytest.raises(ValueError):
        rv.review(cancel_d(), CTX, NOW)
    assert rv.review(place_d(), CTX, NOW).verdict == "proceed"
    assert not rv.needs_review(place_d(), NOW) and not rv.needs_review(quote_d(), NOW)  # first placement done
    assert rv.needs_review(take_d(), NOW)  # every Take still
    assert len(msgs.calls) == 1 and json.loads(msgs.calls[0]["messages"][0]["content"].split("\n")[1])[
        "action"] == "reprice"

    monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: _Script(place_d()))
    for run in ("r1", "r2"):  # two runs on the SAME Store: each run reviews its first placement again
        order: list[str] = []
        ag, _ = _agent(tmp_path / "a", monkeypatch, ApproveAll, order)
        ag.tick(NOW)
        ag.tick(NOW + timedelta(seconds=10))
        assert order.count("veto") == 1, run  # the first placement only, not the second tick's
        monkeypatch.undo()
        monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: _Script(place_d()))
    # Decision records only: since 4a the first run's orders really rest, so the second run's reconcile may HALT on
    # them (a `state` record), which is not what this test counts
    recs = [r for r in _records(tmp_path / "a") if r["k"] not in ("config", "state")]
    assert [r.get("rv") for r in recs] == [{"v": "proceed", "c": "ok"}, None] * 2


def test_vetoed_reprice_place_keeps_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    """Q-10-6 condition (R71): a veto Hold on a Reprice PLACE never blocks or delays a Reprice CANCEL. The cancel goes
    to the executor in the same tick, unchanged and unreviewed; only the place becomes a Hold."""
    monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: _Script(cancel_d(), place_d()))
    use_recorded_feeds(monkeypatch)
    c, msgs = client(HOLD)
    monkeypatch.setattr(llm_mod, "make_veto_llm", lambda p, secrets, store: AnthropicVetoReviewer(c))
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    ag.risk = ApproveAll(ag.policy, ag.store)
    ag.risk.order = []
    ag.startup()
    applied: list[Decision] = []
    real_apply = ag.ex.apply

    def spy(d: Decision) -> Any:
        applied.append(d)
        return real_apply(d)

    monkeypatch.setattr(ag.ex, "apply", spy)
    out = ag.tick(NOW)
    assert [(d.kind, d.reprice_phase) for d in applied] == [(DecisionKind.REPRICE, "cancel")]
    assert [(d.kind, d.code) for d in out] == [(DecisionKind.REPRICE, "reprice_cancel"),
                                              (DecisionKind.HOLD, "veto_hold")]
    assert len(msgs.calls) == 1  # only the place was reviewed
    recs = [r for r in _records(tmp_path) if r["k"] != "config"]
    assert "rv" not in recs[0] and recs[1]["rv"] == {"v": "hold", "c": "price_suspect"}
