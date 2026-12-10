"""Phase 0 compliance checks.

Run: python tools/check_policy.py
Checks:
  1. no exam-prep style wording in any committed text file
  2. no Tencent-platform SDK tokens in source code
  3. no banned licenses in dependency manifests
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_TERMS = [
    "\u5907\u8003", "\u9762\u8bd5", "\u9898\u5e93", "\u95ed\u5377", "\u624b\u6495",
    "\u53cd\u62f7\u6253", "\u62bc\u9898", "\u5b66\u4e60\u7b14\u8bb0",
    "\u5b66\u4e60\u8d44\u6599", "\u8bad\u7ec3\u8425",
]

TENCENT_TOKENS = ["wxauto", "uiautomation", "openclaw", "weixin_login", "wechat", "tencent"]

BANNED_LICENSE_TOKENS = ["AGPL", "LGPL", "Fish Audio Community", "Open WebUI License"]

TEXT_SUFFIXES = {".py", ".md", ".toml", ".txt", ".yml", ".yaml", ".json", ".html", ".js", ".ts"}
CODE_DIRS = ["src", "tests"]
CODE_FILES = ["pyproject.toml", "requirements.txt", "Dockerfile", "docker-compose.yml"]
DEP_FILES = ["pyproject.toml", "requirements.txt", "Dockerfile"]


def iter_text_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        parts = set(rel.parts)
        if parts & {".git", ".venv", "__pycache__", "node_modules", "dist", "build"}:
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name == "Dockerfile":
            yield path


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def main() -> int:
    problems: list[str] = []

    for path in iter_text_files():
        content = read_text(path)
        for term in FORBIDDEN_TERMS:
            if term in content:
                problems.append(f"[wording] {path.relative_to(ROOT)}: {term}")

    code_paths = [ROOT / d for d in CODE_DIRS] + [ROOT / f for f in CODE_FILES]
    for base in code_paths:
        if base.is_dir():
            candidates = [p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES]
        elif base.exists():
            candidates = [base]
        else:
            candidates = []
        for path in candidates:
            content = read_text(path)
            for token in TENCENT_TOKENS:
                if token.lower() in content.lower():
                    problems.append(f"[platform] {path.relative_to(ROOT)}: {token}")

    for name in DEP_FILES:
        path = ROOT / name
        if path.exists():
            content = read_text(path)
            for token in BANNED_LICENSE_TOKENS:
                if token.lower() in content.lower():
                    problems.append(f"[license] {name}: {token}")

    if problems:
        print("Policy violations found:")
        for item in problems:
            print(" -", item)
        return 1

    print("Policy checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
