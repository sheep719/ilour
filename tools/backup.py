"""Create a full local backup (source + data) for manual safekeeping.

Usage: python tools/backup.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import get_settings  # noqa: E402
from src.ops import UpdateManager  # noqa: E402
from src.security.secrets import SecretRing  # noqa: E402
from src.storage.repository import SQLiteRepository  # noqa: E402


def main() -> int:
    settings = get_settings()
    repo = SQLiteRepository(settings.db_path)
    try:
        ring = SecretRing(repo, Path(settings.data_dir) / ".secret.key")
        manager = UpdateManager(ROOT, repo, ring, backup_dir=settings.backup_dir)
        target = manager.backup_full()
        print(f"backup created: {target}")
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
