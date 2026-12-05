"""Obligation metrics (R51, R116): uptime, spread and depth per market, pure over the record log. Lane 1, ticket 5.

A market is "quoted" from a Quote, or a Reprice place phase, that carries both a bid and an ask, until the next
record that takes the orders off: a Pull, a Reprice cancel phase, a one-sided Quote or Reprice, an account-wide
`state` change to HALTED, or a new `config` record (the start of a run cancels all orders, R27). Refuse and Hold
leave the orders as they are. Over the window:

- uptime: quoted time / window time, in percent;
- spread: time-weighted mean of (ask - bid) in cents, over the quoted time;
- depth: time-weighted mean of the quote size `s` in USD (per side), over the quoted time.

Anyone can run this from the public topic: `python -m mercatrix.metrics --jsonl <path>` or `--topic <id>`.
"""

from __future__ import annotations

import argparse
import base64
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from mercatrix.domain import MarketId
from mercatrix.records import DecisionRecord, decode

STUB = False


@dataclass(frozen=True)
class Obligation:
    market: MarketId
    two_sided_uptime_pct: float
    avg_spread_c: float
    quoted_depth_usd: float


@dataclass
class _Acc:
    quoted_s: float = 0.0
    spread_s: float = 0.0  # spread (cents) x seconds
    depth_s: float = 0.0  # size (USD) x seconds


def _num(v: object) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _time(f: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(f["t"]))


def compute(records: Iterable[DecisionRecord], window: tuple[datetime, datetime]) -> list[Obligation]:
    start, end = window
    total = (end - start).total_seconds()
    ordered = sorted((r.fields for r in records), key=_time)  # stable: equal times keep the log order
    acc: dict[str, _Acc] = {}
    live: dict[str, tuple[datetime, float, float]] = {}  # market -> (since, spread_c, size_usd) while quoted

    def close(m: str, at: datetime) -> None:
        since, spread, size = live.pop(m)
        lo, hi = max(since, start), min(at, end)
        secs = (hi - lo).total_seconds()
        if secs > 0:
            a = acc[m]
            a.quoted_s += secs
            a.spread_s += spread * secs
            a.depth_s += size * secs

    for f in ordered:
        k, m, at = f.get("k"), f.get("m"), _time(f)
        if k == "config" or (k == "state" and f.get("to") == "HALTED"):
            for open_m in list(live):
                close(open_m, at)
            continue
        if not isinstance(m, str):
            continue
        acc.setdefault(m, _Acc())
        bid, ask, size = _num(f.get("b")), _num(f.get("a")), _num(f.get("s"))
        places = k == "quote" or (k == "reprice" and f.get("rph") == "place")
        if k in ("quote", "reprice", "pull"):
            if m in live:
                close(m, at)
            if places and bid is not None and ask is not None and size is not None:
                live[m] = (at, ask - bid, size)
    for m in list(live):
        close(m, end)

    out = []
    for m in sorted(acc):
        a = acc[m]
        out.append(Obligation(
            market=MarketId(m),
            two_sided_uptime_pct=100.0 * a.quoted_s / total if total > 0 else 0.0,
            avg_spread_c=a.spread_s / a.quoted_s if a.quoted_s else 0.0,
            quoted_depth_usd=a.depth_s / a.quoted_s if a.quoted_s else 0.0,
        ))
    return out


# --- reading the log (R116) --------------------------------------------------------------------


def _mirror_default(network: str) -> str:
    from mercatrix.venue.endpoints import MIRROR_BASE_URLS

    return MIRROR_BASE_URLS["testnet" if network == "testnet" else "mainnet"]


def fetch_topic_records(topic: str, mirror_base_url: str, transport: httpx.BaseTransport | None = None
                        ) -> list[DecisionRecord]:
    """Every message of a topic from the mirror node (read-only GETs, paged); messages that are not Mercatrix
    records are skipped."""
    out: list[DecisionRecord] = []
    with httpx.Client(base_url=mirror_base_url.rstrip("/"), timeout=15.0, transport=transport) as http:
        path = f"/api/v1/topics/{topic}/messages"
        params: dict[str, str] | None = {"limit": "100", "order": "asc"}
        for _ in range(10_000):  # a hard stop against a paging loop
            r = http.get(path, params=params)
            r.raise_for_status()
            data: dict[str, Any] = r.json()
            for row in data.get("messages") or []:
                try:
                    out.append(decode(base64.b64decode(row["message"])))
                except ValueError:
                    continue
            nxt = (data.get("links") or {}).get("next")
            if not nxt:
                return out
            path, params = nxt, None
    raise RuntimeError("mirror node paging did not end")


def read_jsonl(path: str) -> list[DecisionRecord]:
    from mercatrix.hcslog import read_paper_log

    return [decode(rec) for _, rec in read_paper_log(path)]


def format_table(rows: Sequence[Obligation]) -> str:
    lines = ["market uptime_pct avg_spread_c depth_usd"]
    for o in rows:
        lines.append(f"{o.market} {o.two_sided_uptime_pct:.1f} {o.avg_spread_c:.2f} {o.quoted_depth_usd:.2f}")
    return "\n".join(lines)


def _when(text: str) -> datetime:
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mercatrix.metrics",
                                 description="Obligation table (uptime, spread, depth per market) from records alone.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--jsonl", help="a PAPER record log")
    src.add_argument("--topic", help="an HCS topic id, read from the mirror node")
    ap.add_argument("--network", choices=["mainnet", "testnet"], default="mainnet")
    ap.add_argument("--mirror-url", help="mirror node base URL (default: the public node of --network)")
    ap.add_argument("--from", dest="start", help="window start, ISO 8601 (default: the first record)")
    ap.add_argument("--to", dest="end", help="window end, ISO 8601 (default: the last record)")
    args = ap.parse_args(argv)
    recs = read_jsonl(args.jsonl) if args.jsonl else fetch_topic_records(
        args.topic, args.mirror_url or _mirror_default(args.network))
    if not recs:
        print("no records", file=sys.stderr)
        return 1
    times = [_time(r.fields) for r in recs]
    window = (_when(args.start) if args.start else min(times), _when(args.end) if args.end else max(times))
    print(format_table(compute(recs, window)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
