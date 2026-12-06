"""web: FastAPI read API, judge-try, ask-the-agent and the one-way stop endpoint. Lane 2, tickets 1b, 11 and 19.

No signing key and no order path (R8). It writes only two kinds of Store event: `stop_request` (POST /stop) and
`llm_spend` with bucket `try` (through the judge-try panel). `OwnKindsStore` makes that a rule of the code.
"""

from __future__ import annotations

import hmac
import json
import sys
import threading
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from mercatrix.ask import QUESTION_MAX, AskPanel, AskRateLimited
from mercatrix.domain import MarketId, MatchClass, PlantedId, RuleDiff, TryAnswer
from mercatrix.hcslog import read_paper_log
from mercatrix.livemarket import LiveMarket, UnknownLiveMarket
from mercatrix.pricer import RH_HEX
from mercatrix.store import EventKind, Store, StoreEvent
from mercatrix.trypanel import (
    PAUSED_MESSAGE,
    TryPanel,
    TryPaused,
    TryRateLimited,
    TryUnavailable,
    UnknownMarket,
    clause_kind,
    read_failed,
    verbatim_clause,
)

if TYPE_CHECKING:
    from mercatrix.policy import Policy
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets

STOP_HEADER = "x-stop-secret"
REASON_MAX = 200
STATUS_RECENT = timedelta(minutes=5)  # the agent writes a status event every tick; look at recent ones first
WEB_BUCKETS: frozenset[str] = frozenset({"try", "ask"})  # judge-try (USD 1) and ask-the-agent (USD 2 a day)
WEB_KINDS: frozenset[str] = frozenset({"stop_request", "llm_spend"})  # R73: the only kinds web writes


class OwnKindsStore:
    """Wraps the Store: reads pass through; a write of any kind except stop_request and llm_spend raises.

    FastAPI runs a sync route in a worker thread and a SQLite connection belongs to one thread, so the wrapper takes
    a Store or a factory; a factory gives each thread its own connection (WAL lets them share the file)."""

    def __init__(self, inner: Store | Callable[[], Store]) -> None:
        self._make = inner if callable(inner) else None
        self._one = None if callable(inner) else inner
        self._local = threading.local()

    @property
    def _inner(self) -> Store:
        if self._one is not None:
            return self._one
        if not hasattr(self._local, "store"):
            assert self._make is not None
            self._local.store = self._make()
        store: Store = self._local.store
        return store

    def append(self, e: StoreEvent) -> None:
        self.append_many([e])

    def append_many(self, es: Sequence[StoreEvent]) -> None:
        for e in es:
            if e.kind not in WEB_KINDS:
                raise ValueError(f"web may not write {e.kind}")
            if e.kind == "llm_spend" and e.data.get("bucket") not in WEB_BUCKETS:
                raise ValueError("web writes only the try bucket or the ask bucket")
        self._inner.append_many(es)

    def events(self, kind: EventKind, since: datetime | None = None) -> Iterable[StoreEvent]:
        return self._inner.events(kind, since)


def stop_endpoint(
    store: Store, stop_secret: str | None, given: str | None, reason: str
) -> Literal["REQUESTED", "DENIED"]:
    """R41, R122: one-way. No stop secret set, no secret given or a wrong one: DENIED and nothing written. The right
    secret (constant-time compare): append one `stop_request` and answer REQUESTED. The agent applies it (ticket 4a);
    a missing `source` reads as CLI there, so web says "web"."""
    if not stop_secret or given is None or not hmac.compare_digest(given.encode(), stop_secret.encode()):
        return "DENIED"
    store.append(StoreEvent("stop_request", datetime.now(UTC),
                            {"request_id": uuid.uuid4().hex, "source": "web", "reason": reason[:REASON_MAX]}))
    return "REQUESTED"


def _last_status(store: Store, now: datetime) -> dict[str, object] | None:
    """The latest `status` event data. Reads the last minutes first; an agent that stopped long ago falls back to
    the whole history (rare, and it costs one read)."""
    events = list(store.events("status", now - STATUS_RECENT)) or list(store.events("status"))
    return events[-1].data if events else None


def rule_rows(store: Store, market: MarketId) -> list[tuple[str, RuleDiff]]:
    """R98: the latest `identity_result` per reference of one market, joined with the `rule_text` events by text
    hash. The clause is the evidence quote (from the `rule_read` events) found verbatim in the reference text; the
    Identity check's own code-made line when no quote fits. Reads the Store only; no LLM call."""
    latest: dict[str, dict[str, Any]] = {}
    for e in store.events("identity_result"):
        if e.data.get("market") == str(market):
            latest[str(e.data.get("ref", ""))] = e.data  # later events replace earlier ones
    if not latest:
        return []
    texts: dict[str, str] = {}
    for e in store.events("rule_text"):
        texts.setdefault(str(e.data["h"]), str(e.data["text"]))
    quotes: dict[str, list[str]] = {}
    reads: dict[str, dict[str, Any]] = {}
    for e in store.events("rule_read"):
        read = e.data.get("read")
        if isinstance(read, dict):
            quotes[str(e.data["h"])] = [str(q) for q in read.get("evidence_quotes", [])]
            reads[str(e.data["h"])] = read
    rows: list[tuple[str, RuleDiff]] = []
    for ref, d in latest.items():
        ref_hash = d.get("ref_hash")
        venue_text = texts.get(str(d.get("venue_hash")), "")
        ref_text = texts.get(str(ref_hash)) if ref_hash else None
        coded = d.get("clause")
        clause = str(coded) if coded is not None else None
        if ref_hash and ref_text is not None:
            clause = verbatim_clause(clause, quotes.get(str(ref_hash), ()), ref_text) or clause
        rows.append((ref, RuleDiff(venue_text=venue_text, ref_text=ref_text, clause=clause,
                                   match=MatchClass(str(d["match"])),
                                   venue_read=reads.get(str(d.get("venue_hash"))),
                                   ref_read=reads.get(str(ref_hash)) if ref_hash else None,
                                   venue_hash8=str(d["venue_hash"])[:RH_HEX] if d.get("venue_hash") else None,
                                   ref_hash8=str(ref_hash)[:RH_HEX] if ref_hash else None)))
    return rows


def get_rules(store: Store, market: MarketId) -> list[RuleDiff]:
    return [d for _, d in rule_rows(store, market)]


def get_records(p: Policy, jsonl_path: str) -> list[dict[str, object]] | None:
    """R103: the PAPER records in log order as {"seq", "rec"}; None (-> 404) in LIVE, file not read."""
    if p.mode != "PAPER":
        return None
    return [{"seq": seq, "rec": json.loads(rec)} for seq, rec in read_paper_log(jsonl_path)]


class TryBody(BaseModel):
    """Exactly one of `market` (a live Prism market id) and `planted` (a stored text). No free text (D15)."""

    model_config = ConfigDict(extra="forbid")
    market: str | None = Field(default=None, max_length=100)
    planted: PlantedId | None = None


class AskBody(BaseModel):
    """One question. No history, no tools, nothing else (ticket 19)."""

    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=QUESTION_MAX)


class StopBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="stop endpoint", max_length=REASON_MAX)


def answer_json(a: TryAnswer) -> dict[str, Any]:
    out = asdict(a)
    out["match"] = a.match.value
    out["would"] = a.would.value
    if read_failed(a):
        out["match"] = None  # nothing was read: no Match class to show
    if a.diff is not None:
        out["diff"]["match"] = a.diff.match.value
        out["diff"]["clause_kind"] = clause_kind(a.diff.clause, a.diff.ref_text)
    return out


def make_app(
    p: Policy,
    jsonl_path: str,
    *,
    store: Store | Callable[[], Store] | None = None,
    panel: TryPanel | None = None,
    ask: AskPanel | None = None,
    stop_secret: str | None = None,
    cors_origin: str | None = None,
    live: LiveMarket | None = None,
) -> FastAPI:
    """`make_app(p, jsonl_path)` serves /records only (ticket 1b). With a Store: /status, /stop, /rules; with a
    panel too: /try. CORS goes to `cors_origin` only (R74, R110); none given: no CORS header at all."""
    app = FastAPI(title="mercatrix web")
    if cors_origin:
        app.add_middleware(CORSMiddleware, allow_origins=[cors_origin], allow_methods=["GET", "POST"],
                           allow_headers=["content-type", STOP_HEADER])
    own = OwnKindsStore(store) if store is not None else None

    @app.get("/records")
    def records() -> list[dict[str, object]]:
        out = get_records(p, jsonl_path)
        if out is None:
            raise HTTPException(status_code=404, detail="records are PAPER only; LIVE reads the mirror node")
        return out

    @app.get("/live/{market}")
    def live_market(market: str) -> dict[str, Any]:
        """Ticket 26: depth, reference quotes and the agent's fair price of one open market, each with the age of the agent's
        read. Built only from the newest /status: no outward read. A market not in the newest /status is a 404."""
        if live is None:
            raise HTTPException(status_code=404, detail="no live market layer")
        try:
            return live.snapshot(MarketId(market))
        except UnknownLiveMarket:
            raise HTTPException(status_code=404, detail="not an open market") from None

    if own is None:
        return app

    @app.get("/status")
    def status() -> dict[str, object]:
        s = _last_status(own, datetime.now(UTC))
        if s is None:
            return {"state": "starting"}  # 200 before the first tick: a 404 would fail the container healthcheck
        return s

    @app.post("/stop")
    def stop(request: Request, body: StopBody | None = None) -> JSONResponse:
        result = stop_endpoint(own, stop_secret, request.headers.get(STOP_HEADER), (body or StopBody()).reason)
        return JSONResponse({"result": result}, status_code=200 if result == "REQUESTED" else 403)

    @app.get("/rules/{market}")
    def rules(market: str) -> list[dict[str, object]]:
        rows = rule_rows(own, MarketId(market))
        if not rows:
            raise HTTPException(status_code=404, detail="no identity result for this market")
        return [{"ref": ref, **asdict(d), "match": d.match.value, "clause_kind": clause_kind(d.clause, d.ref_text)}
                for ref, d in rows]

    if panel is not None:

        @app.post("/try")
        def try_it(request: Request, body: TryBody) -> JSONResponse:
            if (body.market is None) == (body.planted is None):
                raise HTTPException(status_code=422, detail="give exactly one of market and planted")
            visitor = request.client.host if request.client else "unknown"
            if body.market is not None and own is not None:  # a market press reads Prism; a planted one does not
                st = _last_status(own, datetime.now(UTC))
                if st is not None and st.get("trading_state") == "HALTED" and st.get("cause") == "venue_refused":
                    return JSONResponse({"detail": PAUSED_MESSAGE}, status_code=503)  # no Prism read: same egress IP
            try:
                a = panel.answer(MarketId(body.market) if body.market else None, body.planted, visitor)
            except TryRateLimited as e:
                return JSONResponse({"detail": "rate limit"}, status_code=429,
                                    headers={"Retry-After": str(int(e.retry_after_s) + 1)})
            except UnknownMarket:
                raise HTTPException(status_code=404, detail="unknown market") from None
            except TryPaused:
                return JSONResponse({"detail": PAUSED_MESSAGE}, status_code=503)
            except TryUnavailable:
                raise HTTPException(status_code=503, detail="a public read failed; try again") from None
            return JSONResponse(answer_json(a))

    if ask is not None:

        @app.post("/ask")
        def ask_it(request: Request, body: AskBody) -> JSONResponse:
            visitor = request.client.host if request.client else "unknown"
            try:
                out = ask.answer(body.question, visitor)
            except AskRateLimited as e:
                return JSONResponse({"detail": "rate limit"}, status_code=429,
                                    headers={"Retry-After": str(int(e.retry_after_s) + 1)})
            return JSONResponse(asdict(out))

    return app


def build_app(rt: RuntimeConfig, secrets: Secrets) -> FastAPI:
    """The composition for `python -m mercatrix.web`: Policy, Store and the judge-try panel, through the factories."""
    from mercatrix import ask as ask_mod
    from mercatrix import policy as policy_mod
    from mercatrix import store as store_mod
    from mercatrix import trypanel as trypanel_mod

    p, p_hash = policy_mod.load_policy(rt.policy_path)
    store = OwnKindsStore(lambda: store_mod.make_store(rt))
    ask = ask_mod.make_ask(p, p_hash, rt, secrets, store, lambda: _last_status(store, datetime.now(UTC)))
    return make_app(p, rt.jsonl_path, store=store, panel=trypanel_mod.make_trypanel(p, rt, secrets, store), ask=ask,
                    stop_secret=secrets.stop_secret, cors_origin=rt.cors_origin, live=_build_live(store))


def _build_live(store: Store) -> LiveMarket:
    """The live view of the board: built only from the newest /status in the Store. It reads nothing outward."""
    return LiveMarket(lambda: _last_status(store, datetime.now(UTC)))


def main() -> int:
    """`python -m mercatrix.web`: env config (R110) and secrets (R83), then serve on WEB_HOST:WEB_PORT."""
    import os

    from mercatrix.runtime import ConfigMissing, load_runtime
    from mercatrix.secrets import SecretsMissing, load_secrets

    try:
        rt = load_runtime("web")
        secrets = load_secrets("web", rt.mode)
    except (ConfigMissing, SecretsMissing, ValueError) as e:
        print(f"mercatrix web: start refused: {e}", file=sys.stderr)
        return 2
    import uvicorn

    uvicorn.run(build_app(rt, secrets), host=os.environ.get("WEB_HOST", "0.0.0.0"),
                port=int(os.environ.get("WEB_PORT", "8000")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
