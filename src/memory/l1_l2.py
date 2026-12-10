"""M08 L1 working memory + L2 episodic log.

L1 is an in-process bounded window (current N turns, injected wholesale).
L2 is durable raw-episode storage queried by round_id / time window, going
through the M14 repository (design 4.4).

Layer semantics are informed by general short/long-term memory patterns common
in agent frameworks; implementation is authored here, no code copied.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from typing import Any

from src.storage.repository import Repository


class WorkingMemory:
    """Bounded per-session deque of recent turns (L1)."""

    def __init__(self, capacity: int = 8) -> None:
        self.capacity = capacity
        self._windows: dict[str, deque[dict[str, str]]] = defaultdict(
            lambda: deque(maxlen=capacity)
        )

    def push(self, session_key: str, role: str, content: str) -> None:
        self._windows[session_key].append({"role": role, "content": content})

    def get(self, session_key: str) -> list[dict[str, str]]:
        return list(self._windows.get(session_key, []))

    def clear(self, session_key: str) -> None:
        self._windows.pop(session_key, None)


class EpisodicLog:
    """Durable raw-episode log with scoped queries (L2)."""

    def __init__(self, repository: Repository) -> None:
        self.repo = repository

    def record(
        self,
        session_key: str,
        role: str,
        content: str,
        tenant_id: str = "default",
        user_id: str = "user",
        persona_id: str = "",
        round_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        round_id = round_id or uuid.uuid4().hex
        self.repo.append_episode(
            round_id, session_key, role, content,
            tenant_id=tenant_id, user_id=user_id, persona_id=persona_id,
            metadata=metadata,
        )
        return round_id

    def record_turn(
        self,
        session_key: str,
        user_text: str,
        reply_text: str,
        tenant_id: str = "default",
        user_id: str = "user",
        persona_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> str:
        """Record one complete round (user + assistant) under the same round_id."""
        round_id = uuid.uuid4().hex
        self.record(session_key, "user", user_text, tenant_id, user_id, persona_id, round_id, metadata)
        self.record(session_key, "assistant", reply_text, tenant_id, user_id, persona_id, round_id, metadata)
        return round_id

    def by_round(self, round_id: str) -> list[dict[str, Any]]:
        return self.repo.get_episodes(round_id=round_id)

    def by_time(self, since: float, until: float | None = None,
                session_key: str | None = None) -> list[dict[str, Any]]:
        return self.repo.get_episodes(session_key=session_key, since=since, until=until)

    def by_scope(
        self, tenant_id: str, user_id: str, persona_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        return self.repo.get_episodes(
            tenant_id=tenant_id, user_id=user_id, persona_id=persona_id, limit=limit
        )

    def recent(self, session_key: str, limit: int = 8) -> list[dict[str, Any]]:
        episodes = self.repo.get_episodes(session_key=session_key)
        return episodes[-limit:]
