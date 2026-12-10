"""Phase 2+ attribution check for reused open-source code.

Rules (docs/00-decisions.md, 2026-12-10 revision):
  1. Every reused snippet must have a THIRD_PARTY.md row with source/license/file.
  2. License texts of reused code must exist under third_party/licenses/.
  3. A single upstream project must not contribute more than 20% of source lines.
  4. Total contributed lines must not exceed 70% of source lines.

Run: python tools/check_attribution.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "THIRD_PARTY.md"
LICENSES = ROOT / "third_party" / "licenses"
MAX_RATIO_PER_PROJECT = 0.20
MAX_RATIO_TOTAL = 0.70


def parse_rows(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6:
            continue
        if cells[0] in {"引入文件", "---", "（待引入时填写）"} or set(cells[0]) <= {"-", ":"}:
            continue
        rows.append(cells)
    return rows


def count_source_lines() -> int:
    total = 0
    for path in (ROOT / "src").rglob("*.py"):
        total += sum(1 for _ in path.read_text(encoding="utf-8", errors="ignore").splitlines())
    return total


def main() -> int:
    problems: list[str] = []
    if not REGISTRY.exists():
        print("THIRD_PARTY.md missing.")
        return 1

    rows = parse_rows(REGISTRY.read_text(encoding="utf-8"))
    active = [r for r in rows if r[0] and r[0] != "（待引入时填写）"]

    for r in active:
        if not r[0] or not r[1] or not r[3] or not r[4]:
            problems.append(f"[registry] incomplete row: {r[:5]}")

    # License text presence for each distinct project.
    license_files = list(LICENSES.glob("*.txt")) if LICENSES.exists() else []
    for project in {r[1] for r in active}:
        # Match by project short name (last path segment) to allow flexible
        # license filenames such as "vaderSentiment-MIT.txt".
        short = project.rstrip("/").split("/")[-1].lower()
        if not any(short in f.name.lower() for f in license_files):
            problems.append(f"[license] missing text for {project} in third_party/licenses/")

    # Ratio check: rough line-count estimate per project from registry files.
    total_lines = count_source_lines()
    contributed_total = 0
    seen_files: set[str] = set()
    for project in sorted({r[1] for r in active}):
        files = [r[0] for r in active if r[1] == project and r[0] not in seen_files]
        contributed = 0
        for rel in files:
            seen_files.add(rel)
            path = ROOT / rel
            if path.exists():
                contributed += sum(1 for _ in path.read_text(encoding="utf-8", errors="ignore").splitlines())
        contributed_total += contributed
        if total_lines and contributed / total_lines > MAX_RATIO_PER_PROJECT:
            problems.append(
                f"[ratio] {project} contributes {contributed}/{total_lines} lines "
                f"({contributed / total_lines:.0%} > {MAX_RATIO_PER_PROJECT:.0%})"
            )
    if total_lines and contributed_total / total_lines > MAX_RATIO_TOTAL:
        problems.append(
            f"[ratio-total] all upstream projects contribute {contributed_total}/{total_lines} lines "
            f"({contributed_total / total_lines:.0%} > {MAX_RATIO_TOTAL:.0%})"
        )

    if problems:
        print("Attribution violations found:")
        for p in problems:
            print(" -", p)
        return 1

    print(f"Attribution checks passed ({len(active)} registered entries, {total_lines} source lines).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
