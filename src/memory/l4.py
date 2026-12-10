"""M08 L4 summary memory: periodic compaction + emotion diary.

When unsummarized episodes exceed a threshold, they are compressed via the LLM
gateway into a durable summary stored in the repository. Summaries are scoped by
tenant/user/persona and can be injected into prompts. No external code copied.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from src.storage.repository import Repository


class Summarizer(Protocol):
    async def summarize(self, text: str) -> str: ...


class LLMSummarizer:
    def __init__(self, gateway: Any) -> None:
        self.gateway = gateway

    async def summarize(self, text: str) -> str:
        result = await self.gateway.chat([
            {"role": "system", "content": "把下面这段对话压缩成简短的中文摘要，只保留事实、偏好和重要事件，不超过100字。"},
            {"role": "user", "content": text},
        ])
        return str(getattr(result, "content", "") or "").strip()


class SummaryMemory:
    def __init__(
        self,
        repository: Repository,
        summarizer: Summarizer,
        threshold: int = 10,
    ) -> None:
        self.repo = repository
        self.summarizer = summarizer
        self.threshold = threshold

    def _key(self, tenant_id: str, user_id: str, persona_id: str) -> str:
        return f"summary::{tenant_id}::{user_id}::{persona_id}"

    def _diary_key(self, tenant_id: str, user_id: str, persona_id: str) -> str:
        return f"diary::{tenant_id}::{user_id}::{persona_id}"

    def get_summary(self, tenant_id: str, user_id: str, persona_id: str = "") -> str:
        return str(self.repo.get_config(self._key(tenant_id, user_id, persona_id), "") or "")

    def get_diary(self, tenant_id: str, user_id: str, persona_id: str = "") -> list[str]:
        raw = self.repo.get_config(self._diary_key(tenant_id, user_id, persona_id), [])
        return list(raw or [])

    async def maybe_compact(
        self,
        tenant_id: str,
        user_id: str,
        persona_id: str = "",
        force: bool = False,
    ) -> str:
        """Compact unsummarized episodes when count >= threshold.

        Returns the (possibly updated) summary. Progress is tracked by the
        last episode id stored alongside the summary.
        """
        key = self._key(tenant_id, user_id, persona_id)
        state = self.repo.get_config(key + "::state", {"last_id": 0, "text": ""})
        last_id = int(state.get("last_id", 0))
        episodes = self.repo.get_episodes(tenant_id=tenant_id, user_id=user_id,
                                          persona_id=persona_id or None)
        new_episodes = [e for e in episodes if int(e["id"]) > last_id]
        if not force and len(new_episodes) < self.threshold:
            return str(state.get("text", ""))

        text = "\n".join(f"{e['role']}: {e['content']}" for e in new_episodes)
        compacted = await self.summarizer.summarize(text)
        previous = str(state.get("text", ""))
        merged = f"{previous}\n{compacted}".strip() if previous else compacted

        self.repo.put_config(key, merged)
        self.repo.put_config(
            key + "::state",
            {"last_id": int(new_episodes[-1]["id"]), "text": merged},
        )
        return merged

    async def write_diary(
        self,
        tenant_id: str,
        user_id: str,
        persona_id: str = "",
        mood: str = "",
        note: str = "",
    ) -> str:
        """Append a short emotion diary entry (LLM-polished when available)."""
        raw = f"今天的心情：{mood}。{note}"
        entry = await self.summarizer.summarize(raw) if raw.strip() else ""
        entry = entry or raw
        key = self._diary_key(tenant_id, user_id, persona_id)
        entries = self.get_diary(tenant_id, user_id, persona_id)
        entries.append(entry)
        self.repo.put_config(key, entries[-30:])  # keep last 30 entries
        return entry

    def context(self, tenant_id: str, user_id: str, persona_id: str = "") -> str:
        summary = self.get_summary(tenant_id, user_id, persona_id)
        if not summary:
            return ""
        return f"[长期摘要]\n{summary}"
