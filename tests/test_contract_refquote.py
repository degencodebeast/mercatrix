"""RefQuote.model_u and pricer.u_at_age: contracts for the pricer u terms (spec R117, R96; 01b contract owner)."""

from __future__ import annotations

import dataclasses
import inspect
from datetime import UTC, datetime

from conftest import PAPER_POLICY

from mercatrix import pricer
from mercatrix.domain import FairPrice, MarketId, Prob, RefKey, RefQuote, Usd
from mercatrix.policy import load_policy

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
KEY = RefKey(venue="price_model:HBAR", market="HBAR-USD", strike_or_bucket="0.25")


def test_refquote_model_u_is_last_and_optional() -> None:
    names = [f.name for f in dataclasses.fields(RefQuote)]
    assert names[-1] == "model_u"
    # existing positional constructors keep working; model_u defaults to None
    q = RefQuote(KEY, Prob(0.4), Usd(0.0), T0, None, "local")
    assert q.model_u is None
    assert RefQuote(KEY, Prob(0.4), Usd(0.0), T0, None, "local", model_u=Prob(0.03)).model_u == 0.03


def test_u_at_age_contract() -> None:
    sig = inspect.signature(pricer.u_at_age)
    assert list(sig.parameters) == ["f", "age_s", "p"]
    p, _ = load_policy(str(PAPER_POLICY))
    f = FairPrice(MarketId("m1"), Prob(0.4), Prob(0.03), 0.01, (KEY,), T0)
    u = pricer.u_at_age(f, 30.0, p)
    assert 0.0 <= u <= 1.0
    assert u >= f.u  # u never narrows with age
    assert pricer.u_at_age(f, 0.0, p) == f.u  # age 0: the base u
    assert pricer.u_at_age(f, 600.0, p) > u > f.u  # grows with age
