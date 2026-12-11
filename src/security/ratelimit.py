"""S6.5 rate limiting: per-user, per-tenant and global token buckets.

In-process and dependency-free. Each scope is a fixed-window counter keyed by
an identifier plus the current window bucket; over-limit calls are rejected
without touching the LLM or storage. A moderate default keeps a single chatty
user from exhausting a shared instance.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LimitResult:
    allowed: bool
    scope: str
    retry_after: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "scope": self.scope,
                "retry_after": round(self.retry_after, 2)}


@dataclass
class _Bucket:
    window_start: float = 0.0
    count: int = 0


class RateLimiter:
    """Fixed-window limiter; thread-safe for FastAPI's mixed sync/async workers."""

    def __init__(
        self,
        per_user: int = 30,
        per_tenant: int = 200,
        global_limit: int = 1000,
        window_seconds: float = 60.0,
    ) -> None:
        self.limits = {
            "user": max(1, per_user),
            "tenant": max(1, per_tenant),
            "global": max(1, global_limit),
        }
        self.window = max(1.0, window_seconds)
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._lock = threading.Lock()
        self._now = time.monotonic

    def _check(self, scope: str, identifier: str, now: float) -> LimitResult:
        key = (scope, identifier)
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None or now - bucket.window_start >= self.window:
                bucket = _Bucket(window_start=now, count=0)
                self._buckets[key] = bucket
            bucket.count += 1
            limit = self.limits[scope]
            if bucket.count > limit:
                retry = max(0.0, self.window - (now - bucket.window_start))
                return LimitResult(False, scope, retry)
            return LimitResult(True, scope)

    def check(self, user_id: str = "", tenant_id: str = "default") -> list[LimitResult]:
        """Evaluate all scopes; caller rejects if any result is disallowed."""
        now = self._now()
        results = [
            self._check("global", "all", now),
            self._check("tenant", tenant_id or "default", now),
        ]
        if user_id:
            results.append(self._check("user", user_id, now))
        return results

    def allows(self, user_id: str = "", tenant_id: str = "default") -> bool:
        return all(r.allowed for r in self.check(user_id, tenant_id))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "limits": dict(self.limits),
                "window_seconds": self.window,
                "tracked_keys": len(self._buckets),
            }
