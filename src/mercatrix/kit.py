"""kit CLI (R105, R125): `init`, `start`, `status`, `stop`, `rearm`, `cash-adjust`. Lane 2, ticket 6.

Thin on purpose. `stop`, `rearm` and `cash-adjust` each append ONE request with a new `request_id` to the Store and
return; the running agent applies them (single writer, R82), so there is no lock branch: the same code runs whether
the agent is up or not. `init` never signs and never touches the chain: it prints the `ops approve` command that
the builder types at step B4 (F8). Config comes from env vars (R110); secrets only through `secrets.py` (R83).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import stat
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from mercatrix.store import EventKind, StoreEvent

POLICY_TEMPLATE = Path(__file__).resolve().parents[2] / "policy" / "policy.paper.toml"  # /app/policy in the image
REASON_MAX = 200


class KitRefused(Exception):
    """The command did nothing. The message names the rule and never carries a secret."""


def _append(kind: EventKind, data: dict[str, object]) -> str:
    """Append one request with a fresh request_id; returns the id. The Store write is durable before return."""
    from mercatrix.runtime import load_runtime
    from mercatrix.store import make_store

    rt = load_runtime("kit")
    request_id = uuid.uuid4().hex
    store = make_store(rt)
    try:
        store.append(StoreEvent(kind, datetime.now(UTC), {"request_id": request_id, **data}))
    finally:
        getattr(store, "close", lambda: None)()
    return request_id


def stop_cli(reason: str) -> str:
    """Q-04a-1b contract: stop_request data {request_id, source: "cli", reason}."""
    return _append("stop_request", {"source": "cli", "reason": reason[:REASON_MAX]})


def rearm_cli(reason: str) -> str:
    return _append("rearm_request", {"source": "cli", "reason": reason[:REASON_MAX]})


def cash_adjust_cli(usd: float, reason: str) -> str:
    """R100: always appends; the CashLedger folds the requests, deduped by request_id."""
    if not math.isfinite(usd) or usd == 0:
        raise KitRefused("cash-adjust: the amount must be a finite, non-zero number")
    return _append("cash_adjust_request", {"usd": usd, "reason": reason[:REASON_MAX]})


def init_cli(directory: Path) -> int:
    """Write policy.toml (read-only, 0444) when absent; check the key parser; print the approve command.

    Never signs: no chain object is built, no transaction is made (F8)."""
    from mercatrix.policy import load_policy

    target = directory / "policy.toml"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if target.exists():
            print(f"policy.toml exists; left as it is ({target})")
        else:
            shutil.copyfile(POLICY_TEMPLATE, target)
            target.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)  # 0444: the agent cannot edit its own limits (R3)
            print(f"policy.toml written read-only from the PAPER template ({target})")
    except PermissionError:
        raise KitRefused(f"cannot write {target}: the directory is read-only here; "
                         "run kit init in a local clone, or give --dir a writable path") from None
    p, _ = load_policy(str(target))
    _check_key_parser()
    print(f"mode: {p.mode}. Set POLICY_PATH={target}, STORE_PATH, JSONL_PATH, HEDERA_NETWORK, MIRROR_BASE_URL,")
    print("HEDERA_ACCOUNT_ID and EVM_ADDRESS, then run: kit start")
    if p.mode == "LIVE":
        print("Allowance (builder step B4, not done here). Run it yourself:")
        print(f"  uv run python -m mercatrix.ops approve --usd {p.capital_cap_usd:g} --yes")
    else:
        print(f"PAPER needs no allowance. For LIVE (builder step B4) you run: "
              f"uv run python -m mercatrix.ops approve --usd {p.capital_cap_usd:g} --yes")
    return 0


def _check_key_parser() -> None:
    """If HEDERA_OPERATOR_KEY is set, prove it parses (no output of the key). Not set: PAPER does not need it."""
    text = os.environ.get("HEDERA_OPERATOR_KEY") or None
    if text is None:
        print("operator key: not set (not needed in PAPER)")
        return
    from mercatrix.secrets import Secrets
    from mercatrix.venue.signer import AllowlistSigner, SignRefused

    account = os.environ.get("HEDERA_ACCOUNT_ID") or "0.0.1"
    signer = AllowlistSigner(Secrets(role="kit", hedera_operator_key=text), {}, 0.0, account_id=account)  # type: ignore[arg-type]
    try:
        signer.public_key()
    except SignRefused:
        raise KitRefused("operator key did not parse") from None
    print("operator key: parses")


def status_cli() -> int:
    """Print the newest `status` Store event (the agent writes one each tick, R113). 1 when there is none."""
    from mercatrix.runtime import load_runtime
    from mercatrix.store import make_store

    store = make_store(load_runtime("kit"))
    try:
        events = list(store.events("status"))
    finally:
        getattr(store, "close", lambda: None)()
    if not events:
        print("no status yet: the agent has not completed a tick", file=sys.stderr)
        return 1
    last = events[-1]
    print(json.dumps({"at": last.at.isoformat(), **last.data}, indent=2, sort_keys=True, default=str))
    return 0


def start_cli(commit_policy: bool) -> int:
    from mercatrix import agent

    return agent.main(["--commit-policy"] if commit_policy else [])


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="kit",
        description="Mercatrix operator CLI. Config comes from env vars (POLICY_PATH, STORE_PATH, ...).",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init", help="write a read-only policy.toml, check the key, print the approve command")
    i.add_argument("--dir", default=".", help="where policy.toml goes (default: here)")
    s = sub.add_parser("start", help="run the agent (preflight, then the tick loop)")
    s.add_argument("--commit-policy", action="store_true", help="write a new config record for an edited Policy")
    sub.add_parser("status", help="print the newest status")
    st = sub.add_parser("stop", help="ask the agent to stop (one stop_request)")
    st.add_argument("--reason", default="kit stop")
    r = sub.add_parser("rearm", help="ask the agent to re-arm after a runtime halt (one rearm_request)")
    r.add_argument("--reason", default="kit rearm", help="your acknowledgement, recorded with the request")
    c = sub.add_parser("cash-adjust", help="record a cash adjustment in USD (one cash_adjust_request)")
    c.add_argument("--usd", type=float, required=True, help="signed amount, not zero")
    c.add_argument("--reason", required=True)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    from mercatrix.runtime import ConfigMissing

    args = _parser().parse_args(argv)
    try:
        if args.cmd == "init":
            return init_cli(Path(args.dir))
        if args.cmd == "start":
            return start_cli(args.commit_policy)
        if args.cmd == "status":
            return status_cli()
        if args.cmd == "stop":
            print(f"stop requested: {stop_cli(args.reason)}")
        elif args.cmd == "rearm":
            print(f"rearm requested: {rearm_cli(args.reason)}")
        else:
            print(f"cash adjustment requested: {cash_adjust_cli(args.usd, args.reason)}")
        return 0
    except (KitRefused, ConfigMissing, ValueError, FileNotFoundError) as e:
        print(f"kit: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
