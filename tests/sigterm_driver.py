"""Subprocess driver for test_sigterm_sweeps (R114): runs `agent.main()` in PAPER with fakes only at the I/O ports
(FakePrism behind the real clients, the recorded feed transport, recorded rule reads), a strategy that quotes and a
pass-through review, so own orders rest when the signal comes. Prints one `TICK <own resting>` line per tick and,
after main() returns, one JSON line with the exit code and the own resting count. Env vars come from the test."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]


def main() -> int:
    import pytest
    from test_tick import Proceed
    from test_tick_risk import Quote4060
    from venue_fakes import paper_order_fakes
    from walking_feeds import use_recorded_feeds

    from mercatrix import agent as agent_mod
    from mercatrix import review as review_mod
    from mercatrix import strategy as strategy_mod

    mp = pytest.MonkeyPatch()
    use_recorded_feeds(mp, clock=lambda: datetime.now(UTC))  # a real-time run: ticks and feed reads share one clock
    made = paper_order_fakes(mp)  # PAPER (Q-06-2): walking-path reads, our orders on make_venue's FakePrism
    mp.setattr(strategy_mod, "make_strategy", lambda p: Quote4060())
    mp.setattr(review_mod, "make_reviewer", lambda p, llm, store: Proceed(p, llm, store))
    mp.setattr(review_mod, "recheck", lambda d, *a, **k: d)
    real_tick = agent_mod.Agent.tick

    def tick(self: agent_mod.Agent, now: object) -> object:
        out = real_tick(self, now)  # type: ignore[arg-type]
        print(f"TICK {len(made[-1].resting())}", flush=True)
        return out

    mp.setattr(agent_mod.Agent, "tick", tick)
    rc = agent_mod.main([])
    print(json.dumps({"rc": rc, "resting": len(made[-1].resting())}), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
