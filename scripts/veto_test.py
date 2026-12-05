"""R72 veto test (builder step B9): score the veto review on the hand-made records, inside the agent spend cap.

One paid run, about 10 calls, worst case under USD 0.20; it refuses to start (no call) above that budget or above
the agent bucket's remaining cap. The spend is charged to the agent bucket in the given Store, so it counts
against the agent cap (USD 4). Needs ANTHROPIC_API_KEY in the environment; without it, it stops before any call.

    uv run python scripts/veto_test.py --store <agent store path> [--policy policy/policy.paper.toml]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from mercatrix.domain import Usd
from mercatrix.identity.rules import SpendMeter
from mercatrix.llm import NoKeyVetoReviewer, make_veto_llm
from mercatrix.policy import load_policy
from mercatrix.review import load_veto_set, score_veto_set
from mercatrix.secrets import Secrets, load_secrets
from mercatrix.store import SqliteStore

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="veto_test", description=__doc__.splitlines()[0])
    ap.add_argument("--store", required=True, help="the agent Store (SQLite); the spend goes to its agent bucket")
    ap.add_argument("--policy", default=str(ROOT / "policy" / "policy.paper.toml"))
    ap.add_argument("--set", default=str(ROOT / "tests" / "fixtures" / "veto" / "veto_set.json"))
    ap.add_argument("--budget", type=float, default=0.20, help="USD; worst case of the whole run must fit")
    args = ap.parse_args(argv)
    p, _ = load_policy(args.policy)
    key = load_secrets("agent", "PAPER").anthropic_api_key
    store = SqliteStore(args.store)
    llm = make_veto_llm(p, Secrets(role="agent", anthropic_api_key=key), store)
    if isinstance(llm, NoKeyVetoReviewer):
        print("veto_test: no ANTHROPIC_API_KEY; nothing called", file=sys.stderr)
        return 2
    spend = SpendMeter(store, "agent", p.llm_cap_agent_usd)
    try:
        score = score_veto_set(load_veto_set(args.set), llm, spend, Usd(args.budget))
    except ValueError as e:
        print(f"veto_test: refused, nothing called: {e}", file=sys.stderr)
        return 2
    for case_id, expect, verdict, code in score.rows:
        mark = "ok " if expect == verdict else "BAD"
        print(f"{mark} {case_id} expected {expect:<7} got {verdict:<7} {code}")
    print(f"veto score {score.correct}/{score.total}; false proceed {score.false_proceed}; "
          f"false hold {score.false_hold}; spend USD {score.spent:.4f} (agent bucket now USD {spend.spent():.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
