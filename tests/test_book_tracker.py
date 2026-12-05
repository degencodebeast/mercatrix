"""R108 BookTracker snapshot, R99 Seed owner in EVM form mapped before any compare."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from conftest import PAPER_POLICY
from venue_fakes import NOW, SEED, M, fake_with_market, http_over, order

from mercatrix.domain import Book, IntentId
from mercatrix.policy import load_policy
from mercatrix.venue.accounts import AccountNormalizer
from mercatrix.venue.book import BookTracker
from mercatrix.venue.prism_read import PrismReadHttp

SEED_EVM = "0x" + "5e" * 20
UUID7 = "01a21f85-7676-7505-957a-962e3c1ac61c"  # recorded Seed bid id: 2026-11-28 00:19:30.038 UTC
START = NOW - timedelta(minutes=5)


def _normalizer() -> AccountNormalizer:
    def mirror(req: httpx.Request) -> httpx.Response:
        if req.url.path == f"/api/v1/accounts/{SEED_EVM}":
            return httpx.Response(200, json={"account": SEED})
        return httpx.Response(404)

    return AccountNormalizer("https://mirror.invalid", 5.0, transport=httpx.MockTransport(mirror))


def test_book_tracker_foreign_snapshot(no_network: None) -> None:
    """Own order excluded; Seed owner in 0.0.x form; UUIDv7 age preferred over first-seen; an order seen before
    start gets first-seen = start."""
    fake = fake_with_market()
    fake.seed(M, [order(UUID7, "BUY_YES", 520_000, owner=SEED_EVM), order("old-seed-ask", "BUY_NO", 400_000,
                                                                          owner=SEED_EVM)])
    now = [NOW]
    read = PrismReadHttp(http_over(fake), owner_of=_normalizer().to_account_id, clock=lambda: now[0])
    tracker = BookTracker(start=START)
    tracker.observe(read.get_book(M))

    fake.seed(M, [order("new-foreign", "BUY_YES", 300_000, owner="0.0.777"), order("own-1", "BUY_YES", 310_000,
                                                                                    owner="0.0.1001")])
    now[0] = NOW + timedelta(seconds=10)
    tracker.observe(read.get_book(M))

    snap = {o.intent: (o.owner, t) for o, t in tracker.snapshot(M, frozenset({IntentId("own-1")}))}
    assert "own-1" not in snap
    assert snap[IntentId(UUID7)][0] == SEED  # EVM form mapped to the Policy's 0.0.x form
    assert snap[IntentId(UUID7)][1] == datetime(2026, 11, 28, 0, 19, 30, 38_000, tzinfo=UTC)  # uuid7, not START
    assert snap[IntentId("old-seed-ask")] == (SEED, START)  # seen before start -> start
    assert snap[IntentId("new-foreign")] == ("0.0.777", NOW + timedelta(seconds=10))  # first seen in read 2
    p, _ = load_policy(str(PAPER_POLICY))
    assert snap[IntentId(UUID7)][0] in p.seed_accounts  # venue_seed can now match (R64, ticket 9 decides)


def test_tracker_maps_owner_from_any_reader() -> None:
    t = BookTracker(start=START, owner_of=_normalizer().to_account_id)
    t.observe(Book(M, (order("x", "BUY_YES", 500_000, owner=SEED_EVM),), NOW))
    ((o, when),) = t.snapshot(M, frozenset())
    assert (o.owner, when) == (SEED, START)


def test_first_seen_kept_across_reads() -> None:
    t = BookTracker(start=START)
    t.observe(Book(M, (), NOW))
    t.observe(Book(M, (order("x", "BUY_YES", 500_000),), NOW + timedelta(seconds=10)))
    t.observe(Book(M, (order("x", "BUY_YES", 500_000),), NOW + timedelta(seconds=20)))
    assert t.first_seen(IntentId("x")) == NOW + timedelta(seconds=10)
    assert t.snapshot(M, frozenset()) == ((order("x", "BUY_YES", 500_000), NOW + timedelta(seconds=10)),)
    assert t.snapshot(M.__class__("unseen"), frozenset()) == ()
