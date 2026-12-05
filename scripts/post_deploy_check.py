#!/usr/bin/env python3
"""Read-only check of a deployed Mercatrix instance (ticket 22).

    python scripts/post_deploy_check.py https://api.example.com --mode PAPER \
        --cors-origin https://dash.example.com --dashboard-url https://dash.example.com
    python scripts/post_deploy_check.py https://api.example.com --mode LIVE --cors-origin ... \
        --dashboard-url ... --topic-id 0.0.10978255 --mirror-base-url https://mainnet-public.mirrornode.hedera.com

It sends GET requests and exactly one OPTIONS request (the CORS preflight). It never sends a write method, never
reads a secret or a shell variable, and never places an order. Every value comes from an argument.
Exit 0 when every check passes, 1 otherwise. Needs only httpx, which is already locked.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

ALLOWED_METHODS = frozenset({"GET", "OPTIONS"})
FOREIGN_ORIGIN = "https://not-the-dashboard.invalid"


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    detail: str
    info: bool = False  # an INFO line is shown but never fails the run


class ReadOnlyClient:
    """Wraps httpx.Client. Any method other than GET or OPTIONS raises before a byte leaves the machine."""

    def __init__(self, client: httpx.Client) -> None:
        self._c = client

    def request(self, method: str, url: str, **kw: object) -> httpx.Response:
        if method.upper() not in ALLOWED_METHODS:
            raise ValueError(f"read-only client: {method} is not allowed")
        return self._c.request(method.upper(), url, **kw)  # type: ignore[arg-type]

    def get(self, url: str, **kw: object) -> httpx.Response:
        return self.request("GET", url, **kw)


def _json(r: httpx.Response) -> object:
    try:
        return r.json()
    except ValueError:
        return None


def _fetch(c: ReadOnlyClient, url: str, **kw: object) -> tuple[httpx.Response | None, str]:
    try:
        return c.get(url, **kw), ""
    except httpx.HTTPError as e:
        return None, f"{type(e).__name__}"


def _status(c: ReadOnlyClient, base: str) -> tuple[dict[str, object] | None, str]:
    r, err = _fetch(c, f"{base}/status")
    if r is None:
        return None, err
    body = _json(r)
    if r.status_code != 200 or not isinstance(body, dict):
        return None, f"HTTP {r.status_code}"
    return body, ""


def _newest_seq(c: ReadOnlyClient, base: str) -> tuple[int | None, str]:
    r, err = _fetch(c, f"{base}/records")
    if r is None:
        return None, err
    body = _json(r)
    if r.status_code != 200 or not isinstance(body, list) or not body:
        return None, f"HTTP {r.status_code}, no records"
    seqs = [x["seq"] for x in body if isinstance(x, dict) and isinstance(x.get("seq"), int)]
    return (max(seqs), "") if seqs else (None, "no seq field")


def run_checks(
    base_url: str,
    *,
    mode: str,
    cors_origin: str,
    dashboard_url: str | None = None,
    topic_id: str | None = None,
    mirror_base_url: str = "https://mainnet-public.mirrornode.hedera.com",
    wait_s: float = 30.0,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Result]:
    if mode not in ("PAPER", "LIVE"):
        raise ValueError("mode must be PAPER or LIVE")
    if mode == "LIVE" and not topic_id:
        raise ValueError("LIVE needs a topic id")
    base = base_url.rstrip("/")
    c = ReadOnlyClient(client or httpx.Client(timeout=10.0))
    out: list[Result] = []

    def add(name: str, ok: bool, detail: str, info: bool = False) -> None:
        out.append(Result(name, ok or info, detail, info))

    first, why = _status(c, base)
    add("status 200", first is not None, why or "ok")
    state = ""
    if first is not None:
        state = str(first.get("trading_state") or first.get("state") or "")
        add("status state", bool(state), state or "no state field")
        label = first.get("mode")
        add("mode label", label == mode, f"server says {label!r}, expected {mode}"
            if label != mode else mode)
    else:
        add("status state", False, "no status")
        add("mode label", False, "no status")

    # The one OPTIONS request: a CORS preflight from the dashboard origin.
    try:
        pre = c.request("OPTIONS", f"{base}/status", headers={
            "Origin": cors_origin, "Access-Control-Request-Method": "GET"})
        got = pre.headers.get("access-control-allow-origin")
        add("cors preflight", pre.status_code == 200 and got == cors_origin,
            f"HTTP {pre.status_code}, allow-origin {got!r}")
    except httpx.HTTPError as e:
        add("cors preflight", False, type(e).__name__)
    foreign, why = _fetch(c, f"{base}/status", headers={"Origin": FOREIGN_ORIGIN})
    leaked = foreign.headers.get("access-control-allow-origin") if foreign is not None else None
    add("cors foreign origin refused", foreign is not None and leaked is None,
        why or ("no allow-origin header" if leaked is None else f"sent allow-origin {leaked!r}"))

    seq0, seq_why = _newest_seq(c, base) if mode == "PAPER" else (None, "")
    if mode == "PAPER":
        rr, rwhy = _fetch(c, f"{base}/records")
        rbody = _json(rr) if rr is not None else None
        add("records route", rr is not None and rr.status_code == 200 and isinstance(rbody, list),
            rwhy or f"HTTP {rr.status_code if rr is not None else '-'}")  # a broken web service in PAPER: FAIL
        add("records present", seq0 is not None, seq_why or f"newest seq {seq0}", info=True)
    else:
        r, why = _fetch(c, f"{base}/records")
        add("records route PAPER only", r is not None and r.status_code == 404,
            why or f"HTTP {r.status_code if r is not None else '-'} (LIVE reads the mirror node)", info=True)

    sleep(wait_s)
    second, _ = _status(c, base)
    moved = first is not None and second is not None and first.get("at") != second.get("at") \
        and second.get("at") is not None
    add("status tick moves", moved, f"at {first.get('at') if first else None} -> {second.get('at') if second else None}")
    if mode == "PAPER":
        seq1, _ = _newest_seq(c, base)
        add("records newest seq moves", seq0 is not None and seq1 is not None and seq1 > seq0,
            f"{seq0} -> {seq1} in {wait_s:g} s (the agent may only hold)", info=True)

    if dashboard_url:
        dash = dashboard_url.rstrip("/")
        page, why = _fetch(c, dash)
        add("dashboard loads", page is not None and page.status_code == 200 and bool(page.text.strip()),
            why or f"HTTP {page.status_code if page is not None else '-'}")
        cfg, why = _fetch(c, f"{dash}/config.js")
        text = cfg.text if cfg is not None and cfg.status_code == 200 else ""
        m_mode = re.search(r'"MODE"\s*:\s*"([A-Z]+)"', text)
        m_api = re.search(r'"API_BASE_URL"\s*:\s*"([^"]*)"', text)
        mode_ok = bool(m_mode) and m_mode.group(1) == mode  # type: ignore[union-attr]
        api_ok = bool(m_api) and m_api.group(1).rstrip("/") == base  # type: ignore[union-attr]
        add("dashboard config", mode_ok and api_ok,
            why or f"MODE {m_mode.group(1) if m_mode else None}, API_BASE_URL {m_api.group(1) if m_api else None}")

    if mode == "LIVE":
        mirror = mirror_base_url.rstrip("/")
        t, why = _fetch(c, f"{mirror}/api/v1/topics/{topic_id}")
        msgs, why2 = _fetch(c, f"{mirror}/api/v1/topics/{topic_id}/messages", params={"limit": "1", "order": "desc"})
        body = _json(msgs) if msgs is not None else None
        rows = body.get("messages") if isinstance(body, dict) else None
        newest = rows[0].get("sequence_number") if isinstance(rows, list) and rows else None
        ok = t is not None and t.status_code == 200 and msgs is not None and msgs.status_code == 200 \
            and newest is not None
        add("mirror topic newest message", ok, why or why2 or f"newest sequence number {newest}")
    return out


def exit_code(results: list[Result]) -> int:
    return 0 if results and all(r.ok for r in results) else 1


def print_table(results: list[Result]) -> None:
    width = max((len(r.name) for r in results), default=4)
    for r in results:
        label = "INFO" if r.info else "PASS" if r.ok else "FAIL"
        print(f"{label}  {r.name.ljust(width)}  {r.detail}")
    print("ALL PASS" if exit_code(results) == 0 else "SOME CHECKS FAILED")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only check of a deployed Mercatrix instance.")
    ap.add_argument("base_url", help="API base URL, e.g. https://api.example.com")
    ap.add_argument("--mode", required=True, choices=["PAPER", "LIVE"], help="the mode you expect")
    ap.add_argument("--cors-origin", required=True, help="the dashboard origin set as CORS_ORIGIN")
    ap.add_argument("--dashboard-url", help="the dashboard URL; checks the page and its config.js")
    ap.add_argument("--topic-id", help="HCS topic id (LIVE)")
    ap.add_argument("--mirror-base-url", default="https://mainnet-public.mirrornode.hedera.com")
    ap.add_argument("--wait", type=float, default=30.0, help="seconds between the two movement samples")
    a = ap.parse_args(argv)
    if a.mode == "LIVE" and not a.topic_id:
        ap.error("--mode LIVE needs --topic-id")
    results = run_checks(a.base_url, mode=a.mode, cors_origin=a.cors_origin, dashboard_url=a.dashboard_url,
                         topic_id=a.topic_id, mirror_base_url=a.mirror_base_url, wait_s=a.wait)
    print_table(results)
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
