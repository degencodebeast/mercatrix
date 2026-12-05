"""Agent: one tick, single writer. `build()` is the one composition root (R90, R109). Lane 1.

build() reaches every part through a `make_*` factory, looked up on its module at call time.
Replacing a stub (or swapping a factory in a test) changes the agent with no edit to this file.
Ticket 1b writes the tick order (R109) and the run loop (R124); ticket 4a/4b the rest.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Literal

import mercatrix.feeds.hub  # noqa: F401  (factory modules resolved at call time)
import mercatrix.identity.rules  # noqa: F401
from mercatrix import executor as executor_mod
from mercatrix import feeds, identity
from mercatrix import hcslog as hcslog_mod
from mercatrix import ledger as ledger_mod
from mercatrix import llm as llm_mod
from mercatrix import policy as policy_mod
from mercatrix import pricer as pricer_mod
from mercatrix import review as review_mod
from mercatrix import risk as risk_mod
from mercatrix import store as store_mod
from mercatrix import strategy as strategy_mod
from mercatrix import venue as venue_mod
from mercatrix.domain import Decision, StateChange, Strategy
from mercatrix.executor import Executor
from mercatrix.feeds.hub import FeedHub
from mercatrix.hcslog import RecordLog
from mercatrix.identity.rules import RuleBook
from mercatrix.ledger import OrderLedger
from mercatrix.policy import Policy
from mercatrix.pricer import PriceBook
from mercatrix.review import Reviewer
from mercatrix.risk import RiskGate
from mercatrix.runtime import RuntimeConfig
from mercatrix.secrets import Secrets
from mercatrix.store import Store
from mercatrix.venue.book import BookTracker
from mercatrix.venue.chain import Chain
from mercatrix.venue.prism_read import PrismRead
from mercatrix.venue.signer import AllowlistSigner

STUB = True


class Agent:
    def __init__(
        self,
        policy: Policy,
        policy_hash_hex: str,
        read: PrismRead,
        feeds: FeedHub,
        rules: RuleBook,
        prices: PriceBook,
        tracker: BookTracker,
        ledger: OrderLedger,
        strategy: Strategy,
        risk: RiskGate,
        reviewer: Reviewer,
        ex: Executor,
        log: RecordLog,
        store: Store,
        chain: Chain,
        signer: AllowlistSigner,
        rt: RuntimeConfig,
        uaid: str,
        run_id: str,
    ) -> None:
        self.policy = policy
        self.policy_hash_hex = policy_hash_hex
        self.read = read
        self.feeds = feeds
        self.rules = rules
        self.prices = prices
        self.tracker = tracker
        self.ledger = ledger
        self.strategy = strategy
        self.risk = risk
        self.reviewer = reviewer
        self.ex = ex
        self.log = log
        self.store = store
        self.chain = chain
        self.signer = signer
        self.rt = rt
        self.uaid = uaid
        self.run_id = run_id

    def startup(self, commit_policy: bool = False) -> None:
        return None

    def apply_requests(self, now: datetime) -> list[StateChange]:
        return []

    def tick(self, now: datetime) -> list[Decision]:
        """Ticket 1b writes the full 7.1 order here (R109). Stub: no Decision."""
        return []

    def shutdown(self, sweep: bool, reason: str) -> None:
        return None

    def run(self) -> None:
        """Ticket 1b: tick every Policy.tick_s until stopped (R124)."""
        return None


def new_run_id(now: datetime) -> str:
    """R112: UUIDv7 (48-bit Unix ms, version 7, variant 10, random rest)."""
    ms = int(now.timestamp() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | (0x7 << 76) | ((rand >> 62) & 0xFFF) << 64 | (0b10 << 62) | (rand & ((1 << 62) - 1))
    h = f"{value:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def compute_uaid(account_id: str, network: Literal["mainnet", "testnet"]) -> str:
    """R48 (ticket 5). Stub: a marked placeholder, never a real HCS-14 id."""
    return f"uaid:stub;nativeId=hedera:{network}:{account_id}"


def build(rt: RuntimeConfig, secrets: Secrets, commit_policy: bool = False) -> Agent:
    """The one composition root: load the Policy, then every make_* factory, in this file only."""
    p, h = policy_mod.load_policy(rt.policy_path)
    store = store_mod.make_store(rt)
    read, orders, chain, signer, tracker = venue_mod.make_venue(p, rt, secrets)
    feed_hub = feeds.hub.make_feeds(p, rt)
    rules = identity.rules.make_rule_book(p, secrets, store, True)
    veto = llm_mod.make_veto_llm(p, secrets, store)
    reviewer = review_mod.make_reviewer(p, veto, store)
    prices = pricer_mod.make_pricer(p)
    strat = strategy_mod.make_strategy(p)
    ledger = ledger_mod.make_ledger(p, store)
    risk = risk_mod.make_risk(p, store)
    ex = executor_mod.make_executor(p, orders, read, ledger, store)
    log = hcslog_mod.make_record_log(p, chain if p.mode == "LIVE" else None, rt.hcs_topic_id, rt.jsonl_path)
    uaid = compute_uaid(rt.account_id or "", rt.hedera_network)
    run_id = new_run_id(datetime.now(UTC))
    return Agent(
        p, h, read, feed_hub, rules, prices, tracker, ledger, strat, risk, reviewer, ex, log, store, chain,
        signer, rt, uaid, run_id,
    )

