"""Ticket 22: scripts/post_deploy_check.py checks a deployed instance with read-only requests only.

No network: every test runs the check against an httpx MockTransport that plays a deployed instance."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "post_deploy_check.py"
BASE = "https://api.example.test"
DASH = "https://dash.example.test"
TOPIC = "0.0.5551212"
MIRROR = "https://mirror.example.test"


def _load():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("post_deploy_check", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["post_deploy_check"] = mod
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no .pyc inside scripts/ (test_hooks reads it)
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = keep
    return mod


pdc = _load()


class Instance:
    """A fake deployed instance. `ticks` moves `at` and the newest record seq on every sleep call."""

    def __init__(self, *, mode: str = "PAPER", cors: str = DASH, routes_missing: tuple[str, ...] = (),
                 starting: bool = False, frozen: bool = False, dash_mode: str | None = None,
                 dash_api: str = BASE, topic_ok: bool = True) -> None:
        self.mode, self.cors, self.missing = mode, cors, routes_missing
        self.starting, self.frozen = starting, frozen
        self.dash_mode, self.dash_api, self.topic_ok = dash_mode or mode, dash_api, topic_ok
        self.n = 0
        self.seen: list[tuple[str, str]] = []

    def sleep(self, _s: float) -> None:
        if not self.frozen:
            self.n += 1

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.seen.append((req.method, str(req.url)))
        path, origin = req.url.path, req.headers.get("origin")
        if req.url.host == "dash.example.test":
            if path == "/config.js":
                return httpx.Response(200, text=f'window.MX_CONFIG = {{"API_BASE_URL": "{self.dash_api}", '
                                                f'"MODE": "{self.dash_mode}"}};')
            return httpx.Response(200, text="<html>dashboard</html>")
        if req.url.host == "mirror.example.test":
            if not self.topic_ok:
                return httpx.Response(404, json={})
            if path.endswith("/messages"):
                return httpx.Response(200, json={"messages": [{"sequence_number": 7 + self.n}]})
            return httpx.Response(200, json={"topic_id": TOPIC})
        if path in self.missing:
            return httpx.Response(404, json={"detail": "Not Found"})
        headers = {"access-control-allow-origin": self.cors} if origin == self.cors else {}
        if req.method == "OPTIONS":
            return httpx.Response(200, headers={**headers, "access-control-allow-methods": "GET, POST"})
        if path == "/status":
            body = {"state": "starting"} if self.starting else {"mode": self.mode, "trading_state": "ACTIVE",
                                                                  "at": f"2026-12-05T10:00:{self.n:02d}Z"}
            return httpx.Response(200, json=body, headers=headers)
        if path == "/records":
            if self.mode == "LIVE":
                return httpx.Response(404, json={"detail": "PAPER only"})
            recs = [{"seq": i, "rec": {"k": "config" if i == 0 else "hold"}} for i in range(self.n + 1)]
            return httpx.Response(200, json=recs, headers=headers)
        return httpx.Response(404)


def run(inst: Instance, **kw):  # type: ignore[no-untyped-def]
    args = {"mode": "PAPER", "cors_origin": DASH, "dashboard_url": DASH, "wait_s": 30.0, "sleep": inst.sleep}
    args.update(kw)
    client = httpx.Client(transport=httpx.MockTransport(inst.handler))
    return pdc.run_checks(BASE, client=client, **args)


def failed(results) -> set[str]:  # type: ignore[no-untyped-def]
    return {r.name for r in results if not r.ok}


def test_good_paper_deploy_passes() -> None:
    inst = Instance()
    results = run(inst)
    assert failed(results) == set()
    assert pdc.exit_code(results) == 0


def test_good_live_deploy_passes_with_mirror_topic() -> None:
    inst = Instance(mode="LIVE")
    results = run(inst, mode="LIVE", topic_id=TOPIC, mirror_base_url=MIRROR)
    assert failed(results) == set()
    assert any(r.name == "mirror topic newest message" and r.ok for r in results)


def test_wrong_cors_origin_fails() -> None:
    results = run(Instance(cors="https://other.example.test"))
    assert "cors preflight" in failed(results)
    assert pdc.exit_code(results) == 1


def test_cors_header_sent_to_a_foreign_origin_fails() -> None:
    inst = Instance()
    orig = inst.handler

    def open_cors(req: httpx.Request) -> httpx.Response:
        r = orig(req)
        r.headers["access-control-allow-origin"] = "*"
        return r

    client = httpx.Client(transport=httpx.MockTransport(open_cors))
    results = pdc.run_checks(BASE, mode="PAPER", cors_origin=DASH, dashboard_url=DASH, wait_s=1, client=client,
                             sleep=inst.sleep)
    assert "cors foreign origin refused" in failed(results)


@pytest.mark.parametrize("route", ["/status", "/records"])
def test_missing_route_fails(route: str) -> None:
    results = run(Instance(routes_missing=(route,)))
    assert failed(results)
    assert pdc.exit_code(results) == 1


def test_mode_label_mismatch_fails() -> None:
    results = run(Instance(mode="LIVE"), topic_id=TOPIC, mirror_base_url=MIRROR)  # expected PAPER, server says LIVE
    assert "mode label" in failed(results)


def test_starting_state_fails_the_mode_check() -> None:
    assert "mode label" in failed(run(Instance(starting=True)))


def test_frozen_agent_fails_the_movement_checks() -> None:
    bad = failed(run(Instance(frozen=True)))
    assert "status tick moves" in bad
    assert not {r for r in bad if r.startswith("records")}  # records lines are INFO, never FAIL


def test_dashboard_pointing_at_another_api_fails() -> None:
    assert "dashboard config" in failed(run(Instance(dash_api="https://old.example.test")))


def test_dashboard_mode_mismatch_fails() -> None:
    assert "dashboard config" in failed(run(Instance(dash_mode="LIVE")))


def test_live_topic_missing_on_mirror_fails() -> None:
    results = run(Instance(mode="LIVE", topic_ok=False), mode="LIVE", topic_id=TOPIC, mirror_base_url=MIRROR)
    assert "mirror topic newest message" in failed(results)


def test_live_without_topic_argument_is_refused() -> None:
    with pytest.raises(ValueError, match="topic"):
        run(Instance(mode="LIVE"), mode="LIVE")


def test_only_get_and_one_options_are_sent() -> None:
    inst = Instance(mode="LIVE")
    run(inst, mode="LIVE", topic_id=TOPIC, mirror_base_url=MIRROR)
    methods = [m for m, _ in inst.seen]
    assert set(methods) <= {"GET", "OPTIONS"}
    assert methods.count("OPTIONS") == 1


def test_a_write_method_is_refused_before_it_is_sent() -> None:
    inst = Instance()
    guarded = pdc.ReadOnlyClient(httpx.Client(transport=httpx.MockTransport(inst.handler)))
    with pytest.raises(ValueError, match="read-only"):
        guarded.request("DELETE", BASE + "/stop")
    assert inst.seen == []


def test_script_source_has_no_write_call_and_reads_no_key_env() -> None:
    src = SCRIPT.read_text()
    assert not re.search(r"\.(post|put|delete|patch)\(", src, re.IGNORECASE)
    assert not re.search(r"""["'](POST|PUT|DELETE|PATCH)["']""", src, re.IGNORECASE)
    assert "environ" not in src and "getenv" not in src and "dotenv" not in src
    for name in ("KEY", "SECRET", "TOKEN", "STOP_SECRET", "HEDERA_OPERATOR_KEY", "ANTHROPIC"):
        assert name not in src, name


def test_table_prints_pass_and_fail(capsys: pytest.CaptureFixture[str]) -> None:
    results = run(Instance(cors="https://other.example.test"))
    pdc.print_table(results)
    out = capsys.readouterr().out
    assert "PASS" in out and "FAIL" in out and "cors preflight" in out


def test_records_lines_are_info_and_never_fail() -> None:
    results = run(Instance(frozen=True))  # the seq does not move: INFO, not FAIL
    moves = [r for r in results if r.name == "records newest seq moves"]
    assert moves and all(r.info and r.ok for r in moves)
    assert pdc.exit_code(run(Instance())) == 0


def test_live_records_404_is_info_and_keeps_exit_code() -> None:
    results = run(Instance(mode="LIVE"), mode="LIVE", topic_id=TOPIC, mirror_base_url=MIRROR)
    recs = [r for r in results if r.name.startswith("records")]
    assert recs and all(r.info and r.ok for r in recs)
    assert pdc.exit_code(results) == 0


def test_info_lines_print_as_info(capsys: pytest.CaptureFixture[str]) -> None:
    pdc.print_table(run(Instance()))
    assert "INFO  records" in capsys.readouterr().out
