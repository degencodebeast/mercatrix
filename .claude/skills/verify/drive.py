"""Verify driver: PAPER agent run on recorded fixtures, /records, /status, /rules and /try over HTTP (the judge-try
reader is a recorded fake at the RuleReader port), the dashboard views, one real screenshot per view, and the checks.
No network: feeds use the recorded transport.

    uv run python .claude/skills/verify/drive.py [--port 8090] [--out logs/verify]

Exit 0 only when every check passes. Always stops the server it started.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]
HERE = Path(__file__).resolve().parent


def port_free(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def runtime(jsonl: Path, store: Path):
    from mercatrix.runtime import RuntimeConfig

    return RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(ROOT / "policy" / "policy.paper.toml"),
        store_path=str(store), jsonl_path=str(jsonl), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )


def run_agent(jsonl: Path, store: Path, ticks: int, start_offset_s: float = 0) -> None:
    """Run `ticks` Agent ticks in PAPER on a fake clock over the recorded feed transport, through the real
    RiskGate (ticket 4a removed the pass-through test gate)."""
    import pytest
    from walking_feeds import use_recorded_feeds

    from mercatrix import agent as agent_mod
    from mercatrix.secrets import Secrets

    mp = pytest.MonkeyPatch()
    use_recorded_feeds(mp)
    rt = runtime(jsonl, store)
    ag = agent_mod.build(rt, Secrets(role="agent"))
    state = {"now": datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=start_offset_s), "waits": 0}  # real now: the page judges status age

    def wait(seconds: float) -> bool:
        state["now"] += timedelta(seconds=seconds)
        state["waits"] += 1
        return state["waits"] >= ticks

    ag.clock = lambda: state["now"]
    ag.mono = lambda: state["now"].timestamp()
    ag.wait = wait
    ag.startup()
    ag.run()
    mp.undo()
    close = getattr(ag.store, "close", None)
    if close:
        close()


STAND_IN = "[verify stand-in]"
SYNTH = "synthetic records and status appended for views (HBAR market, cut clause, cancel line)"
HBAR = "hbar-synthetic-0001"


def _last_status(store: Path) -> dict:
    from mercatrix.store import SqliteStore

    st = SqliteStore(str(store))
    try:
        return dict(list(st.events("status"))[-1].data)
    finally:
        st.close()


def fresh_status(store: Path) -> None:
    """The page calls a /status older than 30 s stale (M1). Before each shot, append the last status again at the
    real now, so a slow run does not turn the board stale by accident."""
    from mercatrix.store import SqliteStore, StoreEvent

    now = datetime.now(UTC)
    data = _last_status(store)
    data["at"] = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    st = SqliteStore(str(store))
    try:
        st.append(StoreEvent("status", now, data))
    finally:
        st.close()


def add_synthetic(jsonl: Path, store: Path) -> dict[str, int]:
    """Recorded-case stand-ins, labelled on screen (L18): a second market (HBAR) with a quote, a reprice and a
    would_cross hold, a state record, a hold with a CUT clause (R130) and a Refuse that carries cancels (R134).
    Records go through the real encoder and the PAPER log writer. Returns the seq of the cut-clause and cancel records."""
    from mercatrix.hcslog import JsonlLog, read_paper_log
    from mercatrix.records import decode, encode_fields
    from mercatrix.store import SqliteStore, StoreEvent

    data = _last_status(store)
    cfg = next(decode(raw).fields for _, raw in read_paper_log(str(jsonl)) if decode(raw).fields["k"] == "config")
    base = {"v": 1, "ph": cfg["ph"][:8], "ri": cfg["ri"], "id": cfg["id"]}
    now = datetime.now(UTC).replace(microsecond=0)
    btc = data["markets"][0]["market"]
    log = JsonlLog(str(jsonl), data["uaid"])

    def put(offset: int, **f: object) -> int:
        t = (now - timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")
        f["why"] = f"{STAND_IN} {f.get('why', '')}".strip()
        return log.submit(encode_fields({**base, "t": t, **f}), 1.0).sequence

    cut = "observation single_reading vs any_time_in_period (other event); data source chainlink vs binance 1m cand..."
    put(90, k="quote", m=HBAR, code="quote", f=7.5, u=1.5, d=2.0, b=5.5, a=9.5, s=1.0, mc="ADJUSTABLE", why="F 7.5c u 1.5c delta 2.0c; bid 5.5c ask 9.5c")
    put(70, k="reprice", m=HBAR, code="reprice_cancel", rid="r1", rph="cancel", f=8.0, u=1.5, why="cancelled bid 5.5c, ask 9.5c; fair moved")
    put(60, k="reprice", m=HBAR, code="reprice_place", rid="r1", rph="place", f=8.0, u=1.5, d=2.0, b=6.0, a=10.0, s=1.0, why="F 8.0c u 1.5c delta 2.0c; bid 6.0c ask 10.0c")
    put(50, k="state", fr="ACTIVE", to="REDUCING", cz="stale_reference", who="risk", why="deribit price older than 120 s")
    put(40, k="hold", m=HBAR, code="would_cross", f=8.0, u=1.5, why="ask 10.0c would cross a resting bid")
    cut_seq = put(30, k="hold", m=btc, code="check_mapping", mc="ADJUSTABLE", cl=cut, f=1.1, u=3.0, ref=["deribit:7489d66e7b9f"], rh=["437a0fc3", "b337f24a"], why="rules may have changed; re-check")
    cancel_seq = put(20, k="refuse", m=btc, code="different", mc="DIFFERENT", rid="r2", rph="cancel", cl="Close on Dec 16 vs touch any time in December", rj=["polymarket:698a764a9523"], rn=1, rh=["437a0fc3", "54d06fa6"], why="cancelled bid 28c; reference rules settle on a different event")
    hb = {"market": HBAR, "title": "Will HBAR be at or above $0.30 on December 16, 2026?", "last_kind": "hold", "last_code": "would_cross",
          "fair": 0.08, "u": 0.015, "our_bid": 60000, "our_ask": 100000, "best_bid": 250000, "best_ask": None, "foreign": [[250000, 2.0, True]], "pulled": False}
    data["markets"] = [data["markets"][0], hb]
    st = SqliteStore(str(store))
    try:
        st.append(StoreEvent("status", datetime.now(UTC), data))
    finally:
        st.close()
    return {"cut": cut_seq, "cancel": cancel_seq}


class AskStandIn:
    """The AskLlm port, recorded: no model, no network. It answers from the newest record it was given and cites it."""

    def ask(self, system: str, user: str):
        import re

        from mercatrix.domain import Usd

        seqs = [int(x) for x in re.findall(r'"seq":(\d+)', user.split("</records>")[0])]
        text = json.dumps({"answer": f"{STAND_IN} The newest record I can read is #{seqs[0]}. Open it to see the decision and its reason.",
                           "cited_seqs": seqs[:1], "cannot_answer": False})
        return text, Usd(0.0), "end_turn"


def serve(jsonl: Path, store: Path, port: int, banner: str | None = None):
    """The web app (read API, judge-try panel on recorded fakes) plus the dashboard files, same origin (no CORS)."""
    import httpx
    import uvicorn
    from fastapi.responses import FileResponse, HTMLResponse
    from fastapi.staticfiles import StaticFiles
    from identity_fakes import walking_reader
    from test_feeds_make import router as feed_router

    from mercatrix.ask import AskPanel, paper_records
    from mercatrix.feeds.hub import make_feeds
    from mercatrix.policy import load_policy
    from mercatrix.store import SqliteStore
    from mercatrix.trypanel import make_trypanel
    from mercatrix.livemarket import LiveMarket
    from mercatrix.venue.prism_read import StubPrismRead
    from mercatrix.web import OwnKindsStore, make_app
    from mercatrix.secrets import Secrets

    p, ph = load_policy(str(ROOT / "policy" / "policy.paper.toml"))
    rt = runtime(jsonl, store)
    web_store = OwnKindsStore(lambda: SqliteStore(str(store)))
    feeds = make_feeds(p, rt, transport=httpx.MockTransport(feed_router))
    panel = make_trypanel(p, rt, Secrets(role="web"), web_store, reader=walking_reader(), read=StubPrismRead(), feeds=feeds)
    ask = AskPanel(p, ph, lambda: paper_records(str(jsonl)), lambda: _last_status(store), AskStandIn(), web_store)
    live = LiveMarket(lambda: _last_status(store))  # ticket 26: the live view, built only from /status
    app = make_app(p, str(jsonl), store=web_store, panel=panel, ask=ask, live=live)
    dash = ROOT / "dashboard"

    def page(name: str):
        if banner is None:
            return lambda: FileResponse(dash / name)
        html = (dash / name).read_text().replace(
            "<body>", f'<body>\n<div id="verify-banner" style="background:#b00;color:#fff;font:bold 18px sans-serif;'
                      f'padding:8px">{banner}</div>', 1)
        return lambda: HTMLResponse(html)

    app.add_api_route("/", page("index.html"), methods=["GET"])
    app.add_api_route("/board", page("board.html"), methods=["GET"])
    app.add_api_route("/style.css", lambda: FileResponse(dash / "style.css"), methods=["GET"])
    app.add_api_route("/config.js", lambda: FileResponse(dash / "config.js"), methods=["GET"])
    app.mount("/js", StaticFiles(directory=dash / "js"), name="js")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        if server.started:
            return server, t
        time.sleep(0.1)
    raise RuntimeError("web did not start")


def shoot(base: str, route: str, name: str, out: Path, size: str) -> str:
    png, dom = out / f"{name}.png", out / f"{name}.html"
    subprocess.run([sys.executable, str(HERE / "screenshot.py"), base + route, str(png), "--dom", str(dom), "--size", size], check=True)
    print(f"screenshot: {png} ({png.stat().st_size} bytes)")
    return dom.read_text()


def check(html: str, name: str, needles: list[str], failures: list[str]) -> None:
    for n in needles:
        if n not in html:
            failures.append(f"{name}: {n!r} not in the rendered page")


def stop(server, thread) -> None:
    server.should_exit = True
    thread.join(timeout=5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--out", default=str(ROOT / "logs" / "verify"))
    ap.add_argument("--ticks", type=int, default=2)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if not port_free(a.port):
        print(f"FAIL port {a.port} is bound; refusing to start")
        return 2
    failures: list[str] = []
    server = thread = None
    base = f"http://127.0.0.1:{a.port}"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            jsonl, store = Path(tmp) / "r.jsonl", Path(tmp) / "s.db"
            run_agent(jsonl, store, a.ticks)
            seqs = add_synthetic(jsonl, store)
            banner = SYNTH
            server, thread = serve(jsonl, store, a.port, banner)
            recs = json.load(urllib.request.urlopen(base + "/records", timeout=5))
            fresh_status(store)
            status = json.load(urllib.request.urlopen(base + "/status", timeout=5))
            cfg = [r["rec"] for r in recs if r["rec"].get("k") == "config"]
            decisions = [r for r in recs if r["rec"].get("k") in {"quote", "reprice", "hold", "refuse", "pull", "take"}]
            print(f"records: {len(recs)}, config: {len(cfg)}, decisions: {len(decisions)}, status policy_hash: {str(status.get('policy_hash'))[:8]}")
            if not cfg or len(decisions) < 3:
                failures.append("no config or too few decision records")
            ri = cfg[-1]["ri"] if cfg else "?"
            market = next((r["rec"]["m"] for r in decisions if r["rec"]["m"] != HBAR), "?")
            try:
                live_ok = json.load(urllib.request.urlopen(base + f"/live/{market}", timeout=5))
                if live_ok.get("market") != market or "bids" not in live_ok.get("book", {}) or "fair" not in live_ok:
                    failures.append(f"live: bad shape for a listed market: {str(live_ok)[:200]}")
                print(f"live: 200 for {market[-8:]}, book source {live_ok['book']['source']['state']}")
            except Exception as e:  # noqa: BLE001
                failures.append(f"live: a listed market did not answer 200: {e}")
            try:
                urllib.request.urlopen(base + "/live/not-a-listed-market", timeout=5)
                failures.append("live: an unlisted market answered 200, want 404")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    failures.append(f"live: an unlisted market answered {e.code}, want 404")
            hbar_seq = next((r["seq"] for r in decisions if r["rec"]["m"] == HBAR and r["rec"]["k"] == "hold"), 0)
            wide, tall = "1440,900", "1440,2900"

            def go(route: str, name: str, size: str) -> str:
                fresh_status(store)
                return shoot(base, route, name, out, size)

            home = go("/", "home", wide)
            check(home, "home", [">PAPER<", "Enter the live board", "The market maker that reads the fine print before it quotes.", "Judge path", "Prism and Polymarket both list a Bitcoin 60k market"], failures)
            board = go(f"/board#receipt={hbar_seq}", "board", tall)
            check(board, "board", [">PAPER<", ">EXPERIMENTAL<", ">NOT_PROVEN_EDGE<", "reads the rules of each new market", "<tr data-seq=",
                                   "Decision ladder", "Decision receipt", "Steps", "HBAR timeline", 'aria-label="ACTIVE"', "Quoting inside the limits"], failures)
            if 'class="mkt-card"' in board:
                failures.append("board: the market cards are on /board (D1: one ladder; the cards are on #markets)")
            if board.count('class="ladder"') + board.count('class="ladder stale"') != 1:
                failures.append("board: /board must draw exactly one ladder (D1)")
            check(go(f"/board#receipt={hbar_seq}", "fold-hbar", wide), "fold-hbar", ["HBAR timeline"], failures)
            check(go(f"/board#receipt={seqs['cut']}", "fold-btc", wide), "fold-btc", ["BTC timeline"], failures)
            cut = go(f"/board#receipt={seqs['cut']}", "receipt-cut-clause", tall)
            check(cut, "receipt-cut-clause", ["cut preview, not the whole rule", "Full clause in the rule diff"], failures)
            cancel = go(f"/board#receipt={seqs['cancel']}", "receipt-cancel", tall)
            check(cancel, "receipt-cancel", ["Refuse, cancelled bid 28c"], failures)
            proof = go("/board#proof", "proof", wide)
            check(proof, "proof", ["Proof and identity", f">{ri}<", "Copy", "Short id (computed)"], failures)
            check(go("/board#policy", "policy", wide), "policy", ["Full policy hash"], failures)
            check(go("/board#receipts", "receipts", wide), "receipts", ["Receipts"], failures)
            check(go("/board#markets", "markets", tall), "markets", ['class="mkt-card"', "Rule read", "Venue bid", "Fair price"], failures)
            check(go("/board#proves", "proves", wide), "proves", ["What this proves", "No edge is proven"], failures)
            check(board, "board", ["Ask the agent", "Answers come from an AI reading this agent's public records. It cannot trade."], failures)
            asked = json.load(urllib.request.urlopen(urllib.request.Request(
                base + "/ask", data=json.dumps({"question": "why did you hold?"}).encode(), headers={"content-type": "application/json"}), timeout=10))
            print(f"ask: kind {asked['kind']}, cited {asked['cited_seqs']}")
            if asked["kind"] != "answer" or not asked["cited_seqs"] or asked["cited_seqs"][0] not in {r["seq"] for r in recs}:
                failures.append(f"ask: no answer citing a real record: {asked}")
            check(go("/board#try", "try", wide), "try", ["Judge try", "TEST INPUT", "Planted text 1"], failures)
            check(go(f"/board#rules={market}", "rules", wide), "rules", ["Rule diff", "Venue rule text"], failures)
            audit = go("/board#audit", "audit", wide)
            check(audit, "audit", ["HCS audit", ">MATCH<", "No edge is proven", "Verify a record's short id"], failures)
            if ">MISMATCH<" in audit or ">CHANGED<" in audit:
                failures.append("audit: the policy-hash badge is not an exact MATCH")
            stop(server, thread)
            server = None
        with tempfile.TemporaryDirectory() as tmp:  # a stale /status: the agent ran 10 minutes ago and stopped (M1)
            jsonl, store = Path(tmp) / "r.jsonl", Path(tmp) / "s.db"
            run_agent(jsonl, store, a.ticks, start_offset_s=600)
            server, thread = serve(jsonl, store, a.port, None)
            stale = shoot(base, "/board", "stale", out, wide)
            check(stale, "stale", ["Agent not ticking since", "UNKNOWN (stale)", " as of "], failures)
            if "Quoting inside the limits" in stale or 'aria-label="ACTIVE"' in stale:
                failures.append("stale: the board shows ACTIVE or 'Quoting inside the limits' from stale data")
            stop(server, thread)
            server = None
        with tempfile.TemporaryDirectory() as tmp:  # an agent that has not ticked: /status says "starting"
            jsonl, store = Path(tmp) / "r.jsonl", Path(tmp) / "s.db"
            jsonl.write_text("")
            from mercatrix.store import SqliteStore
            SqliteStore(str(store)).close()
            server, thread = serve(jsonl, store, a.port, None)
            starting = shoot(base, "/board", "starting", out, wide)
            check(starting, "starting", ["starting since", "STARTING"], failures)
    except Exception as e:  # noqa: BLE001
        failures.append(f"{type(e).__name__}: {e}")
    finally:
        if server is not None:
            stop(server, thread)
    if not port_free(a.port) and os.environ.get("VERIFY_STRICT_PORT", "1") == "1":
        failures.append(f"port {a.port} still bound after stop")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import overflow  # the 390 px overflow check on the real-size fixture

    failures += overflow.check(8097)
    for f in failures:
        print("FAIL", f)
    print("VERIFY", "GREEN" if not failures else "RED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
