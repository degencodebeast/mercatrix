"""Verify driver for the walking path: PAPER agent run on recorded fixtures, /records over HTTP,
dashboard page, one real screenshot, and the PAPER/ri checks. No network: feeds use the recorded transport.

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


def run_agent(jsonl: Path, store: Path, ticks: int) -> None:
    """Run `ticks` Agent ticks in PAPER on a fake clock over the recorded feed transport, through the real
    RiskGate (ticket 4a removed the pass-through test gate)."""
    import pytest
    from walking_feeds import use_recorded_feeds

    from mercatrix import agent as agent_mod
    from mercatrix.runtime import RuntimeConfig
    from mercatrix.secrets import Secrets

    mp = pytest.MonkeyPatch()
    use_recorded_feeds(mp)
    rt = RuntimeConfig(
        role="agent", mode="PAPER", policy_path=str(ROOT / "policy" / "policy.paper.toml"),
        store_path=str(store), jsonl_path=str(jsonl), hedera_network="testnet", account_id="0.0.1",
        evm_address="0x" + "0" * 40, hcs_topic_id=None, mirror_base_url="https://mirror.invalid", cors_origin=None,
    )
    ag = agent_mod.build(rt, Secrets(role="agent"))
    state = {"now": datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC), "waits": 0}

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


def serve(jsonl: Path, port: int):
    import uvicorn
    from fastapi.responses import FileResponse

    from mercatrix.policy import load_policy
    from mercatrix.web import make_app

    p, _ = load_policy(str(ROOT / "policy" / "policy.paper.toml"))
    app = make_app(p, str(jsonl))
    app.add_api_route("/", lambda: FileResponse(ROOT / "dashboard" / "index.html"), methods=["GET"])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        if server.started:
            return server, t
        time.sleep(0.1)
    raise RuntimeError("web did not start")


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
    server = None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            jsonl, store = Path(tmp) / "r.jsonl", Path(tmp) / "s.db"
            run_agent(jsonl, store, a.ticks)
            server, thread = serve(jsonl, a.port)
            base = f"http://127.0.0.1:{a.port}"
            recs = json.load(urllib.request.urlopen(base + "/records", timeout=5))
            cfg = [r["rec"] for r in recs if r["rec"].get("k") == "config"]
            decisions = [r["rec"] for r in recs if r["rec"].get("k") in {"quote", "reprice", "hold", "refuse", "pull", "take"}]
            print(f"records: {len(recs)}, config: {len(cfg)}, decisions: {len(decisions)}")
            if not cfg or not decisions:
                failures.append("no config or decision records")
            ri = cfg[-1]["ri"] if cfg else None
            png = out / "dashboard.png"
            dom = out / "dashboard.html"
            subprocess.run([sys.executable, str(HERE / "screenshot.py"), base + "/", str(png), "--dom", str(dom)], check=True)
            html = dom.read_text()
            if ">PAPER<" not in html:
                failures.append("PAPER label not in the rendered page")
            if ri is None or f">{ri}<" not in html:
                failures.append("run `ri` of the config record not shown in the page")
            if "<tr><td>" not in html:
                failures.append("no decision row in the page")
            print(f"screenshot: {png} ({png.stat().st_size} bytes)")
    except Exception as e:  # noqa: BLE001
        failures.append(f"{type(e).__name__}: {e}")
    finally:
        if server is not None:
            server.should_exit = True
            thread.join(timeout=5)
    if not port_free(a.port) and os.environ.get("VERIFY_STRICT_PORT", "1") == "1":
        failures.append(f"port {a.port} still bound after stop")
    for f in failures:
        print("FAIL", f)
    print("VERIFY", "GREEN" if not failures else "RED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
