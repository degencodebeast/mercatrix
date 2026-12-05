"""web: FastAPI read API + the one-way stop endpoint. Lane 2, ticket 11 (GET /records: ticket 1b, real).

`make_app` holds the routes. Ticket 11 adds /status, /try, /stop and /rules/{market} here.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal

from fastapi import FastAPI, HTTPException

from mercatrix.domain import MarketId, RuleDiff
from mercatrix.hcslog import read_paper_log

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.store import Store

STUB = True  # stop_endpoint and get_rules: ticket 11


def stop_endpoint(secret_header: str) -> Literal["REQUESTED", "DENIED"]:
    """Stub: always DENIED, writes nothing."""
    return "DENIED"


def get_rules(store: Store, market: MarketId) -> list[RuleDiff]:
    return []


def get_records(p: Policy, jsonl_path: str) -> list[dict[str, object]] | None:
    """R103: the PAPER records in log order as {"seq", "rec"}; None (-> 404) in LIVE, file not read."""
    if p.mode != "PAPER":
        return None
    return [{"seq": seq, "rec": json.loads(rec)} for seq, rec in read_paper_log(jsonl_path)]


def make_app(p: Policy, jsonl_path: str) -> FastAPI:
    app = FastAPI(title="mercatrix web")

    @app.get("/records")
    def records() -> list[dict[str, object]]:
        out = get_records(p, jsonl_path)
        if out is None:
            raise HTTPException(status_code=404, detail="records are PAPER only; LIVE reads the mirror node")
        return out

    return app
