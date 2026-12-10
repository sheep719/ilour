"""Media store, S4.6: safe on-disk storage with retention.

Guards enforced on every write:

  * filename sanitisation — path separators, ``..`` and control characters
    are stripped, so a malicious name cannot escape the media root;
  * extension allowlist — only image/audio files the pipeline actually
    produces are accepted;
  * size limit — anything above ``media_max_bytes`` is rejected;
  * retention — ``prune()`` deletes files older than the configured window
    (default 72h), called by the housekeeping job.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

_UNSAFE_PAT = re.compile(r"[^\w.\-\u4e00-\u9fa5]+")
ALLOWED_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".mp3", ".wav", ".ogg", ".webm", ".m4a",
})
_MIME_BY_SUFFIX = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".webm": "audio/webm", ".m4a": "audio/mp4",
}


@dataclass
class MediaRecord:
    name: str
    path: str
    size: int
    mime: str
    saved_at: float


class MediaStore:
    def __init__(self, root: str | Path, *, max_bytes: int = 20 * 1024 * 1024,
                 retention_hours: int = 72) -> None:
        self.root = Path(root)
        self.max_bytes = max_bytes
        self.retention_hours = retention_hours

    # --- validation ---------------------------------------------------------
    @staticmethod
    def sanitize_name(filename: str) -> str:
        base = Path(filename.replace("\\", "/")).name  # kill any traversal
        cleaned = _UNSAFE_PAT.sub("_", base).strip("._") or "media"
        return cleaned[:120]

    def _validate(self, filename: str, data: bytes) -> str:
        name = self.sanitize_name(filename)
        suffix = Path(name).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise ValueError(f"unsupported media type: {suffix or '(none)'}")
        if not data:
            raise ValueError("empty media payload")
        if len(data) > self.max_bytes:
            raise ValueError(f"media exceeds size limit ({len(data)} > {self.max_bytes})")
        return name

    # --- operations -----------------------------------------------------------
    def save(self, filename: str, data: bytes) -> MediaRecord:
        name = self._validate(filename, data)
        self.root.mkdir(parents=True, exist_ok=True)
        # never overwrite: prefix with a millisecond stamp on collision
        target = self.root / name
        if target.exists():
            stem, suffix = target.stem, target.suffix
            target = self.root / f"{stem}-{int(time.time() * 1000)}{suffix}"
        target.write_bytes(data)
        return MediaRecord(
            name=target.name, path=str(target), size=len(data),
            mime=_MIME_BY_SUFFIX.get(target.suffix.lower(), "application/octet-stream"),
            saved_at=time.time(),
        )

    def list(self) -> list[dict]:
        if not self.root.exists():
            return []
        records = []
        for f in sorted(self.root.iterdir()):
            if f.is_file():
                stat = f.stat()
                records.append({
                    "name": f.name, "size": stat.st_size,
                    "mime": _MIME_BY_SUFFIX.get(f.suffix.lower(), "application/octet-stream"),
                    "saved_at": stat.st_mtime,
                })
        return records

    def prune(self, *, now: float | None = None) -> int:
        """Delete files older than the retention window; returns count removed."""
        now = now if now is not None else time.time()
        cutoff = now - self.retention_hours * 3600
        if not self.root.exists():
            return 0
        removed = 0
        for f in sorted(self.root.iterdir()):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError:
                continue
        return removed
