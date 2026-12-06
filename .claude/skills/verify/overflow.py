"""The 390 px overflow check (Mercatrix dashboard). No network: a loopback file server and headless Chrome via screenshot.py.

    python .claude/skills/verify/overflow.py [--port 8097]

Loads dashboard/tests/harness/measure.html (a 390 px frame round the real views on the real-size PAPER fixture, plain and stressed with long
unbroken words) and fails when the page is wider than 390 px (document scrollWidth) or when a table cell breaks inside a word shorter than 12 characters. A deliberate scroll box may be wider inside; the page may not.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SHOT = Path(__file__).resolve().parent / "screenshot.py"
WIDTH = 390
CASES = [("board", "0"), ("board", "1"), ("receipts", "1"), ("markets", "1")]


def check(port: int) -> list[str]:
    failures: list[str] = []
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "-b", "127.0.0.1", "-d", str(ROOT / "dashboard")],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.8)
        with tempfile.TemporaryDirectory() as tmp:
            for view, stress in CASES:
                dom = Path(tmp) / f"{view}{stress}.html"
                url = f"http://127.0.0.1:{port}/tests/harness/measure.html?v={view}&stress={stress}"
                r = subprocess.run([sys.executable, str(SHOT), url, str(Path(tmp) / "x.png"), "--dom", str(dom), "--size", "600,900"], capture_output=True, text=True)
                name = f"overflow {view} stress={stress}"
                m = re.search(r'<pre id="out">(.*?)</pre>', dom.read_text() if dom.exists() else "", re.S)
                if r.returncode != 0 or not m:
                    failures.append(f"{name}: no result from the page")
                    continue
                try:
                    out = json.loads(html.unescape(m.group(1)))
                except ValueError:
                    failures.append(f"{name}: page did not finish")
                    continue
                if out["elements"] < 200:
                    failures.append(f"{name}: the views did not draw ({out['elements']} elements)")
                if out.get("wordBreaks"):
                    failures.append(f"{name}: a table cell breaks inside a short word at {WIDTH} px: {out['wordBreaks'][:4]}")
                if out["scrollWidth"] > WIDTH:
                    failures.append(f"{name}: the page is {out['scrollWidth']} px wide at {WIDTH} px; wider: {out['leaks'][:3]}")
    finally:
        server.terminate()
        server.wait()
    return failures


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8097)
    a = ap.parse_args()
    failures = check(a.port)
    for f in failures:
        print("FAIL", f)
    print("OVERFLOW", "GREEN" if not failures else "RED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
