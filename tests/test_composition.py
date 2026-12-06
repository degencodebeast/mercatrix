"""R90: stub-in-place skeleton and the one composition root."""

from __future__ import annotations

import ast
import importlib
import pkgutil
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import PAPER_POLICY, REPO_ROOT
from identity_fakes import walking_dated_key, walking_reader
from test_feeds_make import router as feed_router
from walking_feeds import use_recorded_prism_reads

import mercatrix
from mercatrix import agent as agent_mod
from mercatrix.domain import Decision, DecisionKind, MarketView, MatchClass, Usd
from mercatrix.feeds import hub as feeds_hub
from mercatrix.feeds.model import YEAR_S, digital_prob
from mercatrix.identity import rules as rules_mod
from mercatrix.identity.check import identity_check, ref_requests
from mercatrix.identity.rules import RuleBook, SpendMeter
from mercatrix.pricer import fair_price
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.walking_path import WALKING_CLOSES_AT, WALKING_MARKET

FACTORIES = {
    "mercatrix.store": "make_store",
    "mercatrix.venue": "make_venue",
    "mercatrix.feeds.hub": "make_feeds",
    "mercatrix.identity.rules": "make_rule_book",
    "mercatrix.llm": "make_veto_llm",
    "mercatrix.review": "make_reviewer",
    "mercatrix.pricer": "make_pricer",
    "mercatrix.strategy": "make_strategy",
    "mercatrix.ledger": "make_ledger",
    "mercatrix.risk": "make_risk",
    "mercatrix.executor": "make_executor",
    "mercatrix.hcslog": "make_record_log",
}


def _rt(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(PAPER_POLICY), store_path=str(tmp_path / "s.db"),
        jsonl_path=str(tmp_path / "r.jsonl"), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid",
        cors_origin=None,
    )


def test_composition_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    calls: dict[str, object] = {}
    for mod_name, fn_name in FACTORIES.items():
        mod = importlib.import_module(mod_name)
        real = getattr(mod, fn_name)

        def spy(*a: object, _real: object = real, _name: str = fn_name, **k: object) -> object:
            out = _real(*a, **k)  # type: ignore[operator]
            calls[_name] = out
            return out

        monkeypatch.setattr(mod, fn_name, spy)
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    assert set(calls) == set(FACTORIES.values())
    read, orders, chain, signer, tracker = calls["make_venue"]  # type: ignore[misc]
    parts = {
        "store": calls["make_store"], "feeds": calls["make_feeds"], "rules": calls["make_rule_book"],
        "reviewer": calls["make_reviewer"], "prices": calls["make_pricer"], "strategy": calls["make_strategy"],
        "ledger": calls["make_ledger"], "risk": calls["make_risk"], "ex": calls["make_executor"],
        "log": calls["make_record_log"], "read": read, "chain": chain, "signer": signer, "tracker": tracker,
    }
    for attr, obj in parts.items():
        assert getattr(ag, attr) is obj, attr
    assert ag.ex.orders is orders  # type: ignore[attr-defined]
    assert ag.reviewer.llm is calls["make_veto_llm"]  # type: ignore[attr-defined]


def test_factory_swap_changes_behavior(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent_src = Path(agent_mod.__file__).read_bytes()

    class QuoteEverything:
        def decide(self, v: MarketView, p: object) -> list[Decision]:
            return [Decision(v.market.market, DecisionKind.REFUSE, "fake", "fake", None, None, None, None, None,
                             None, None)]

    rt = _rt(tmp_path)
    use_recorded_prism_reads(monkeypatch)
    before = agent_mod.build(rt, Secrets(role="agent"))
    monkeypatch.setattr("mercatrix.strategy.make_strategy", lambda p: QuoteEverything())
    after = agent_mod.build(rt, Secrets(role="agent"))
    view = MarketView(before.read.get_markets()[0], (), None, "none", None, (), 0.0, (), frozenset(), None,  # type: ignore[arg-type]
                      datetime.now(UTC))
    real = before.strategy.decide(view, before.policy)[0]  # the real strategy: no reference -> Refuse
    assert (real.kind, real.code) == (DecisionKind.REFUSE, "no_reference")
    assert after.strategy.decide(view, after.policy)[0].code == "fake"
    assert Path(agent_mod.__file__).read_bytes() == agent_src


def test_stub_path_gives_one_fair_price(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    # Real feeds, hand-made fixture transport: the Deribit fixture carries the walking instrument.
    use_recorded_prism_reads(monkeypatch)
    real_make = feeds_hub.make_feeds
    monkeypatch.setattr(
        feeds_hub, "make_feeds", lambda p, rt: real_make(p, rt, transport=httpx.MockTransport(feed_router))
    )
    # Fake at the LLM port: the RuleReader answers from recorded P3 reads (ticket 8).
    monkeypatch.setattr(
        rules_mod, "make_rule_book",
        lambda p, secrets, store, record_texts: RuleBook(
            walking_reader(), SpendMeter(store, "agent", Usd(4.0)), store, record_texts, max_gap_h=p.max_gap_h),
    )
    ag = agent_mod.build(_rt(tmp_path), Secrets(role="agent"))
    now = datetime(2026, 12, 5, 7, 0, tzinfo=UTC)
    markets = ag.read.get_markets()
    fairs = []
    for m in markets:
        ids = identity_check(m, ag.feeds.markets(), ag.rules, ag.store)
        if m.market == WALKING_MARKET:
            deribit = [r for r in ids if r.ref == walking_dated_key()]
            assert len(deribit) == 1 and deribit[0].match == MatchClass.ADJUSTABLE
        reqs = ref_requests(ids)
        ag.feeds.poll(reqs)
        quotes = [q for r in reqs if (q := ag.feeds.latest(r.key)) is not None]
        f = fair_price(m.market, ids, quotes, None, now, ag.policy)
        if f is not None:
            fairs.append(f)
    assert len(fairs) == 1
    assert fairs[0].market == WALKING_MARKET
    # The stub pricer passes the quote through, so F is the feed's N(d2) from the fixture's own numbers.
    q = ag.feeds.latest(walking_dated_key())  # identity keys it with the target time
    assert q is not None
    t_years = (WALKING_CLOSES_AT - q.read_at).total_seconds() / YEAR_S
    assert fairs[0].fair == pytest.approx(digital_prob(48800.0, 60000.0, 0.525, t_years), abs=1e-6)
    assert fairs[0].fair == q.yes_prob
    assert fairs[0].sources == (walking_dated_key(),)


def test_every_module_has_stub_flag_or_is_contract() -> None:
    """Each stub module says STUB = True; contract modules (real) have no STUB."""
    real = {"mercatrix", "mercatrix.domain", "mercatrix.policy", "mercatrix.records", "mercatrix.walking_path",
            "mercatrix.feeds",
            "mercatrix.feeds.hub", "mercatrix.feeds.model", "mercatrix.feeds.deribit", "mercatrix.feeds.chainlink",
            "mercatrix.feeds.saucerswap", "mercatrix.feeds.price_model", "mercatrix.feeds.spot",
            "mercatrix.feeds._http", "mercatrix.identity", "mercatrix.secrets", "mercatrix.runtime", "mercatrix.store",
            "mercatrix.agent", "mercatrix.feeds.polymarket", "mercatrix.feeds.kalshi", "mercatrix.feeds.keys", "mercatrix.identity.check", "mercatrix.identity.rules",
            "mercatrix.ledger", "mercatrix.venue.prism_wire", "mercatrix.venue.signer", "mercatrix.venue.chain",
            "mercatrix.venue.accounts", "mercatrix.venue.endpoints", "mercatrix.venue.prism_orders",
            "mercatrix.venue.prism_read", "mercatrix.venue.refusal", "mercatrix.venue.prism_sig", "mercatrix.venue.prism_order_wire",
                "mercatrix.venue.fake", "mercatrix.venue.book", "mercatrix.venue",
            "mercatrix.executor", "mercatrix.ops", "mercatrix.kit",
            "mercatrix.pricer", "mercatrix.strategy", "mercatrix.web", "mercatrix.ask", "mercatrix.trypanel", "mercatrix.llm",
            "mercatrix.review", "mercatrix.risk", "mercatrix.hcslog", "mercatrix.metrics", "mercatrix.cash",
            "mercatrix.livemarket", "mercatrix.lossfold", "mercatrix.preflight", "mercatrix.ens", "mercatrix.venue.ens_sig", "mercatrix.ens_cli", "mercatrix.whytext", "mercatrix.termlog"}
    names = [m.name for m in pkgutil.walk_packages(mercatrix.__path__, "mercatrix.")] + ["mercatrix"]
    for name in names:
        mod = importlib.import_module(name)
        if name in real:
            continue
        assert getattr(mod, "STUB", None) is True, name


def _order_paths(source: str) -> set[str]:
    """Every way a module can reach the Prism order client (R7, R8): a static import of prism_orders in any form,
    a dynamic import (importlib.import_module or __import__) of prism_orders or of a name we cannot read, a star
    import from the venue package, and the make_venue factory (imported by name or called as an attribute)."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [a.name for a in node.names]
            full = [mod] + [f"{mod}.{n}" for n in names]
            if any(n == "prism_orders" or n.endswith(".prism_orders") or ".prism_orders." in n for n in full):
                found.add("import")
            if "*" in names and (mod.startswith("mercatrix.venue") or mod in ("venue", "") or node.level):
                found.add("star")
            if "make_venue" in names:
                found.add("make_venue")
        elif isinstance(node, ast.Import):
            if any(a.name.endswith(".prism_orders") or ".prism_orders." in a.name for a in node.names):
                found.add("import")
        elif isinstance(node, ast.Call):
            f = node.func
            fname = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            if fname in ("import_module", "__import__"):
                arg = node.args[0] if node.args else None
                if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)) or "prism_orders" in arg.value:
                    found.add("dynamic")
        elif isinstance(node, ast.Attribute) and node.attr == "make_venue":
            found.add("make_venue")
    return found


ORDER_IMPORTERS = {"executor.py", "ops.py", "kit.py", "venue/__init__.py", "venue/prism_orders.py"}
# R90 names agent.build() as the ONE composition root: it is the single file outside executor, ops, kit and the
# venue package allowed to reach make_venue (to hand the order client to make_executor), and it may do nothing
# else with the order path (no prism_orders import, no dynamic or star import). Controller ruling, gate 03.
COMPOSITION_ROOT = "agent.py"


def test_only_executor_imports_orders() -> None:
    """R7: only executor, ops, kit and the venue package reach the order client; the composition root may call
    make_venue (to hand the client to make_executor) and nothing else."""
    src = REPO_ROOT / "src" / "mercatrix"
    found = {p.relative_to(src).as_posix(): _order_paths(p.read_text()) for p in src.rglob("*.py")}
    bad = {f: forms for f, forms in found.items() if forms and f not in ORDER_IMPORTERS
           and not (f == COMPOSITION_ROOT and forms == {"make_venue"})}
    assert bad == {}
    assert {"executor.py", "ops.py", "venue/__init__.py"} <= {f for f, forms in found.items() if "import" in forms}


@pytest.mark.parametrize(("source", "form"), [
    ("from mercatrix.venue import prism_orders", "import"),
    ("from mercatrix.venue.prism_orders import PrismOrdersClient", "import"),
    ("import mercatrix.venue.prism_orders", "import"),
    ("from .prism_orders import PrismOrders", "import"),
    ("from . import prism_orders", "import"),
    ("import importlib\nimportlib.import_module('mercatrix.venue.prism_orders')", "dynamic"),
    ("from importlib import import_module\nimport_module('mercatrix.venue.' + name)", "dynamic"),
    ("__import__('mercatrix.venue.prism_orders')", "dynamic"),
    ("from mercatrix.venue.prism_orders import *", "star"),
    ("from mercatrix.venue import *", "star"),
    ("from mercatrix.venue import make_venue", "make_venue"),
    ("from mercatrix import venue\nvenue.make_venue(p, rt, s)", "make_venue"),
])
def test_order_import_scan_catches_every_form(source: str, form: str) -> None:
    assert form in _order_paths(source)


def test_order_import_scan_ignores_other_modules() -> None:
    assert _order_paths("from mercatrix.venue import prism_read\nimport mercatrix.venue.prism_wire\n"
                        "import importlib\nimportlib.import_module('mercatrix.feeds.hub')") == set()


@pytest.mark.parametrize("name", ["mercatrix.store", "mercatrix.secrets", "mercatrix.runtime"])
def test_no_stub_real_modules(name: str) -> None:
    """R91: the real 01a modules carry no STUB flag."""
    assert not hasattr(importlib.import_module(name), "STUB")


def test_stub_signer_refuses() -> None:
    """Guard (L11): ticket 3 keeps this green with the real allowlist signer."""
    from mercatrix.domain import Usd
    from mercatrix.venue.signer import AllowlistSigner, SignRefused, SignRequest

    signer = AllowlistSigner(Secrets(role="agent", hedera_operator_key="k"), {"token_approve_usdc": "0.0.456858"},
                             Usd(4.0), account_id="0.0.1001")
    with pytest.raises(SignRefused):
        signer.sign(SignRequest(kind="token_approve_usdc", target="0.0.1", body=b"x", amount_usd=Usd(1000.0)))


def test_stub_prism_orders_place_rejected() -> None:
    """Guard (L12): no order path in the stubs."""
    from mercatrix.domain import IntentId, MarketId, Micros, Usd
    from mercatrix.venue.prism_orders import StubPrismOrders

    r = StubPrismOrders().place(IntentId("i1"), MarketId("m1"), "BUY_YES", Micros(400_000), Usd(1.0))
    assert r.status == "REJECTED"
