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


def run_agent(jsonl: Path, store: Path, ticks: int) -> bool:
    """Run `ticks` Agent ticks in PAPER on a fake clock over the recorded feed transport. While the RiskGate is
    still a stub (it drops every Quote), the run uses the pass-through test gate of test_e2e_tick_real_parts,
    so the real strategy's Decision reaches the log; it says so, and returns True. Lifts by itself at 4a."""
    import pytest
    from walking_feeds import use_recorded_feeds

    from mercatrix import agent as agent_mod
    from mercatrix import risk as risk_mod
    from mercatrix.secrets import Secrets

    mp = pytest.MonkeyPatch()
    use_recorded_feeds(mp)
    rt = runtime(jsonl, store)
    ag = agent_mod.build(rt, Secrets(role="agent"))
    pass_through = bool(getattr(risk_mod, "STUB", False))
    if pass_through:
        print(PASS_THROUGH)
        ag.risk = ApproveAll(ag.policy, ag.store)
    state = {"now": datetime.now(UTC).replace(microsecond=0), "waits": 0}  # real now: the page judges status age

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
    return pass_through


def serve(jsonl: Path, store: Path, port: int, banner: str | None = None):
    """The web app (read API, judge-try panel on recorded fakes) plus the dashboard files, same origin (no CORS)."""
    import httpx
    import uvicorn
    from fastapi.responses import FileResponse, HTMLResponse
    from fastapi.staticfiles import StaticFiles
    from identity_fakes import walking_reader
    from test_feeds_make import router as feed_router

    from mercatrix.feeds.hub import make_feeds
    from mercatrix.policy import load_policy
    from mercatrix.store import SqliteStore
    from mercatrix.trypanel import make_trypanel
    from mercatrix.venue.prism_read import StubPrismRead
    from mercatrix.web import OwnKindsStore, make_app
    from mercatrix.secrets import Secrets

    p, _ = load_policy(str(ROOT / "policy" / "policy.paper.toml"))
    rt = runtime(jsonl, store)
    web_store = OwnKindsStore(lambda: SqliteStore(str(store)))
    feeds = make_feeds(p, rt, transport=httpx.MockTransport(feed_router))
    panel = make_trypanel(p, rt, Secrets(role="web"), web_store, reader=walking_reader(), read=StubPrismRead(), feeds=feeds)
    app = make_app(p, str(jsonl), store=web_store, panel=panel)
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
            pass_through = run_agent(jsonl, store, a.ticks)
            banner = PASS_THROUGH if pass_through else None
            server, thread = serve(jsonl, store, a.port, banner)
            recs = json.load(urllib.request.urlopen(base + "/records", timeout=5))
            status = json.load(urllib.request.urlopen(base + "/status", timeout=5))
            cfg = [r["rec"] for r in recs if r["rec"].get("k") == "config"]
            decisions = [r for r in recs if r["rec"].get("k") in {"quote", "reprice", "hold", "refuse", "pull", "take"}]
            print(f"records: {len(recs)}, config: {len(cfg)}, decisions: {len(decisions)}, status policy_hash: {str(status.get('policy_hash'))[:8]}")
            if not cfg or not decisions:
                failures.append("no config or decision records")
            ri = cfg[-1]["ri"] if cfg else "?"
            market = decisions[-1]["rec"]["m"] if decisions else "?"
            seq = decisions[-1]["seq"] if decisions else 0
            wide, tall = "1440,900", "1440,2600"
            home = shoot(base, "/", "home", out, wide)
            check(home, "home", [">PAPER<", "Enter the live board", "The market maker that reads the rules before it quotes.", "Judge path"], failures)
            board = shoot(base, f"/board#receipt={seq}", "board", out, tall)
            check(board, "board", [">PAPER<", "EXPERIMENTAL", "NOT_PROVEN_EDGE", "reads the rules of each new market", f">{ri}<", "<tr><td>",
                                   "Decision ladder per market", "Decision receipt", "Pipeline", "Timeline", "Trading state"], failures)
            if pass_through and PASS_THROUGH not in board:
                failures.append("risk pass-through label not shown in the page")
            check(shoot(base, "/board#try", "try", out, wide), "try", ["Judge try", "TEST INPUT", "Planted text 1"], failures)
            check(shoot(base, f"/board#rules={market}", "rules", out, wide), "rules", ["Rule diff", "Venue rule text"], failures)
            audit = shoot(base, "/board#audit", "audit", out, wide)
            check(audit, "audit", ["HCS audit", "MATCH", "No edge is proven", "Verify a record's short id"], failures)
            stop(server, thread)
            server = None
        with tempfile.TemporaryDirectory() as tmp:  # an agent that has not ticked: /status says "starting"
            jsonl, store = Path(tmp) / "r.jsonl", Path(tmp) / "s.db"
            jsonl.write_text("")
            from mercatrix.store import SqliteStore
            SqliteStore(str(store)).close()
            server, thread = serve(jsonl, store, a.port, banner)
            starting = shoot(base, "/board", "starting", out, wide)
            check(starting, "starting", ["starting since", "STARTING"], failures)
    except Exception as e:  # noqa: BLE001
        failures.append(f"{type(e).__name__}: {e}")
    finally:
        if server is not None:
            stop(server, thread)
    if not port_free(a.port) and os.environ.get("VERIFY_STRICT_PORT", "1") == "1":
        failures.append(f"port {a.port} still bound after stop")
    for f in failures:
        print("FAIL", f)
    print("VERIFY", "GREEN" if not failures else "RED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
