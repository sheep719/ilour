"""S6.4 privacy engineering: export, erase, retention and log hygiene."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from src.observability.tracing import redact

logger = logging.getLogger(__name__)


class PrivacyService:
    """Facade for data-subject operations; all persistence via M14 repo."""

    def __init__(self, repo: Any, privacy_days: int = 90,
                 media_store: Any | None = None) -> None:
        self.repo = repo
        self.privacy_days = max(1, int(privacy_days))
        self.media_store = media_store

    def export(self, user_id: str, tenant_id: str = "default") -> dict[str, Any]:
        data = self.repo.export_user_data(user_id, tenant_id)
        self.repo.append_audit(
            "privacy", "privacy.export", user_id, "info",
            {"tenant_id": tenant_id,
             "counts": {k: len(v) for k, v in data.items() if isinstance(v, list)}},
        )
        return data

    def erase(self, user_id: str, tenant_id: str = "default") -> dict[str, int]:
        counts = self.repo.delete_user_data(user_id, tenant_id)
        self.repo.append_audit(
            "privacy", "privacy.erase", user_id, "info",
            {"tenant_id": tenant_id, "counts": counts},
        )
        return counts

    def enforce_retention(self, *, now: float | None = None) -> dict[str, Any]:
        now = now if now is not None else time.time()
        cutoff = now - self.privacy_days * 86400
        counts = self.repo.purge_before(cutoff)
        media_removed = 0
        if self.media_store is not None:
            # Convert day-based policy into the store's hour-based window.
            original = self.media_store.retention_hours
            try:
                self.media_store.retention_hours = self.privacy_days * 24
                media_removed = self.media_store.prune(now=now)
            finally:
                self.media_store.retention_hours = original
        result = {"cutoff": cutoff, "rows": counts, "media": media_removed}
        self.repo.append_audit(
            "privacy", "privacy.retention", "system", "info",
            {"days": self.privacy_days, "rows": counts, "media": media_removed},
        )
        return result

    @staticmethod
    def redact_text(text: str) -> str:
        return redact(str(text or ""))
