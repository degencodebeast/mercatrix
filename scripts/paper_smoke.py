"""R93: PAPER smoke run through Docker. Builds the image, starts agent + web, waits for 3 ticks, checks GET /records,
and always stops what it started. Exit 0 only if every check passes.

    uv run python scripts/paper_smoke.py [--port 8090] [--timeout 240]

PAPER only: FakePrism orders, no HCS write, no key. Needs Docker; the first image build downloads the locked wheels.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "mercatrix-smoke"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", "docker-compose.yml", "-f", "compose.local.yml"]


def fetch(url: str) -> tuple[int, object]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--timeout", type=float, default=240.0)
    ap.add_argument("--ticks", type=int, default=3)
    args = ap.parse_args()
    if listening(args.port):
        print(f"smoke: port {args.port} already has a listener; not touching it", file=sys.stderr)
        return 2
    env = {
        **os.environ,
        "POLICY_PATH": "/app/policy/policy.paper.toml",
        "HEDERA_ACCOUNT_ID": "0.0.1",
        "EVM_ADDRESS": "0x" + "0" * 40,
        "CORS_ORIGIN": f"http://127.0.0.1:{args.port}",
        "FORWARDED_ALLOW_IPS": "127.0.0.1",
    }
    for name in ("HEDERA_OPERATOR_KEY", "ANTHROPIC_API_KEY", "STOP_SECRET", "HCS_TOPIC_ID"):
        env.pop(name, None)  # PAPER smoke holds no key and writes no HCS message
    ok = False
    try:
        up = subprocess.run([*COMPOSE, "up", "-d", "--build"], cwd=ROOT, env=env, check=False)
        if up.returncode != 0:
            print("smoke: compose up failed", file=sys.stderr)
            return 1
        deadline = time.monotonic() + args.timeout
        base = f"http://127.0.0.1:{args.port}"
        recs: list[dict[str, object]] = []
        tick_times: set[str] = set()  # distinct `at` values of GET /status: one per agent tick (R113)
        while time.monotonic() < deadline and len(tick_times) < args.ticks:
            code, body = fetch(f"{base}/records")
            if code == 200 and isinstance(body, list):
                recs = body
            code, body = fetch(f"{base}/status")
            if code == 200 and isinstance(body, dict) and isinstance(body.get("at"), str):
                tick_times.add(body["at"])
            time.sleep(2)
        # PAPER logs only `config` until ticket 4a lands the risk gate, so ticks are counted on /status.
        checks = {
            "GET /records 200 with records": bool(recs),
            "first record k=config": bool(recs) and recs[0]["rec"].get("k") == "config",  # type: ignore[union-attr]
            f">= {args.ticks} ticks seen on GET /status": len(tick_times) >= args.ticks,
        }
        for name, passed in checks.items():
            print(f"{'PASS' if passed else 'FAIL'}: {name}")
        ok = all(checks.values())
    finally:
        subprocess.run([*COMPOSE, "down", "--volumes", "--remove-orphans"], cwd=ROOT, env=env, check=False)
        left = subprocess.run([*COMPOSE, "ps", "-q"], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        if left.stdout.strip() or listening(args.port):
            print("smoke: cleanup incomplete (container or listener remains)", file=sys.stderr)
            ok = False
    print("SMOKE GREEN" if ok else "SMOKE RED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
