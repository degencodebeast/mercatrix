#!/usr/bin/env python3
"""Pre-submit check of README.md and docs/PRIZE_PROOF.md (R78, R95). Standard library only, no network.

    python scripts/check_docs.py

- R78: every claimed or covered row in PRIZE_PROOF has a proof link or a video timestamp, and no row is still
  pending. Rows under "Not claimed" need only a reason.
- R95: the Refuse proof sentence is the same in both files.
- Every relative link in both files names a file that exists.

Prints each problem and exits 1; prints nothing and exits 0 when all pass. It fails until the live run fills
the TODO(13) rows: that is on purpose.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
PROOF = ROOT / "docs" / "PRIZE_PROOF.md"
LINK = re.compile(r"\]\(([^)\s]+)\)")
URL = re.compile(r"https?://\S+")
TIMESTAMP = re.compile(r"\b\d:\d\d\b")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def refuse_sentence(text: str) -> str | None:
    m = re.search(r"^Refuse proof: .*$", text, re.MULTILINE)
    return None if m is None else COMMENT.sub("", m.group(0)).strip()


def proof_rows(text: str) -> list[tuple[str, str, list[str]]]:
    """(section, first cell, all cells) for every table body row outside "Not claimed"."""
    rows: list[tuple[str, str, list[str]]] = []
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif line.startswith("|") and not re.match(r"^\|[-| ]+\|$", line) and section != "Not claimed":
            cells = [c.strip() for c in line.strip("|").split("|")]
            if cells[0] not in ("Rule", "Requirement", "Line"):
                rows.append((section, cells[0], cells))
    return rows


def bad_links(path: Path) -> list[str]:
    out = []
    for target in LINK.findall(COMMENT.sub("", path.read_text())):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        file_part = target.split("#", 1)[0]
        if file_part and not (path.parent / file_part).exists():
            out.append(f"{path.relative_to(ROOT)}: link target missing: {target}")
    return out


def main() -> int:
    problems: list[str] = []
    readme, proof = README.read_text(), PROOF.read_text()
    for section, name, cells in proof_rows(proof):
        visible = COMMENT.sub("", " | ".join(cells[1:]))
        if re.search(r"\bpending\b", visible, re.IGNORECASE):
            problems.append(f"PRIZE_PROOF [{section}] {name}: still pending")
        elif not (LINK.search(visible) or URL.search(visible) or TIMESTAMP.search(visible)):
            problems.append(f"PRIZE_PROOF [{section}] {name}: no proof link or video timestamp")
    a, b = refuse_sentence(readme), refuse_sentence(proof)
    if a is None or b is None or a != b:
        problems.append("R95: the 'Refuse proof:' sentence is missing from one file or differs between them")
    problems += bad_links(README) + bad_links(PROOF)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
