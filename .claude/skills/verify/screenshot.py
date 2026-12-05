"""One screenshot helper for ticket gates and the rehearsal (L17).

    python .claude/skills/verify/screenshot.py URL OUT.png [--dom OUT.html] [--size 1280,800]

Uses a headless Chrome-family browser already installed (no download). Set CHROME_BIN to pick one.
The page gets a virtual-time budget so its fetch() calls finish before the capture.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "google-chrome", "chromium", "chromium-browser", "chrome",
]


def find_browser() -> str:
    env = os.environ.get("CHROME_BIN")
    for c in ([env] if env else []) + CANDIDATES:
        path = c if os.path.isabs(c) and os.access(c, os.X_OK) else shutil.which(c)
        if path:
            return path
    raise SystemExit("no headless browser found; set CHROME_BIN")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("out")
    ap.add_argument("--dom", help="also write the rendered DOM here")
    ap.add_argument("--size", default="1280,800")
    a = ap.parse_args()
    browser = find_browser()
    with tempfile.TemporaryDirectory() as profile:  # own profile: never touches the user's browser
        base = [browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                f"--window-size={a.size}", "--virtual-time-budget=5000"]
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(base + [f"--screenshot={a.out}", a.url], check=True, capture_output=True, timeout=60)
        if a.dom:
            r = subprocess.run(base + ["--dump-dom", a.url], check=True, capture_output=True, timeout=60, text=True)
            Path(a.dom).write_text(r.stdout)
    if not Path(a.out).exists() or Path(a.out).stat().st_size < 1000:
        print("screenshot missing or empty", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
