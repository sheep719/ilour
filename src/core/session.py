"""M04 session manager: per-session queue, debounce, interject and force-stop.

Design 4.2:
  - session_key isolates conversations (tenant + channel + chat_id).
  - An 8s debounce window merges consecutive messages (joined by ``；``).
  - Busy interject cancels the current task and merges new text into pending.
  - ``/stop`` triggers force_stop: cancel and clear the queue.
  - A pending cap prevents one user from exhausting quotas.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from src.config import Settings, get_settings
from src.models.message import OutboundMessage, Segment
from src.storage.repository import Repository
from src.security.ratelimit import RateLimiter
from src.memory.l1_l2 import WorkingMemory, EpisodicLog

# handler(session_key, merged_text, history) -> segments to send
TurnHandler = Callable[[str, str, list[dict[str, str]]], Awaitable[list[Segment]]]


@dataclass
class Session:
    key: str
    pending: list[str] = field(default_factory=list)
    history: list[dict[str, str]] = field(default_factory=list)
    debounce_task: asyncio.Task | None = None
    worker_task: asyncio.Task | None = None
    generation: int = 0


class SessionManager:
    def __init__(
        self,
        handler: TurnHandler,
        settings: Settings | None = None,
        max_pending: int = 50,
        repository: Repository | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.handler = handler
        self.max_pending = max_pending
        self.repo = repository
        self.limiter = limiter
        self.working_memory = WorkingMemory(capacity=8)
        self.episodic_log = EpisodicLog(repository) if repository is not None else None
        self._sessions: dict[str, Session] = {}
        self._senders: list[Callable[[OutboundMessage], Awaitable[None]]] = []

    def add_sender(self, sender: Callable[[OutboundMessage], Awaitable[None]]) -> None:
        self._senders.append(sender)

    def get(self, key: str) -> Session:
        if key in self._sessions:
            return self._sessions[key]
        session = Session(key=key)
        # Restore persisted history on first access (restart recovery).
        if self.repo is not None:
            stored = self.repo.load_session(key)
            if stored:
                session.history = list(stored.get("state", {}).get("history", []))
        self._sessions[key] = session
        return session

    def is_busy(self, key: str) -> bool:
        s = self._sessions.get(key)
        return bool(s and s.worker_task and not s.worker_task.done())

    async def submit(self, key: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if text == self.settings.stop_word:
            await self.force_stop(key)
            return
        if self.limiter is not None:
            parts = key.split("::")
            user_id = parts[2] if len(parts) >= 3 else "default"
            tenant = parts[0] if len(parts) >= 3 else "default"
            results = self.limiter.check(user_id, tenant)
            if not all(r.allowed for r in results):
                scope = next((r.scope for r in results if not r.allowed), "global")
                logging.getLogger(__name__).warning("rate limited submit: scope=%s key=%s", scope, key)
                return  # silently drop; never reach the LLM
        session = self.get(key)
        if len(session.pending) >= self.max_pending:
            # Drop oldest to cap memory for a single user.
            session.pending.pop(0)
        session.pending.append(text)
        self._reset_debounce(session)

    def interject(self, key: str, text: str) -> None:
        """Called while busy: cancel current generation, queue new text next."""
        session = self.get(key)
        if len(session.pending) >= self.max_pending:
            session.pending.pop(0)
        session.pending.append(text)
        session.generation += 1
        if session.worker_task and not session.worker_task.done():
            session.worker_task.cancel()
        self._reset_debounce(session)

    async def force_stop(self, key: str) -> None:
        session = self.get(key)
        session.generation += 1
        session.pending.clear()
        if session.debounce_task and not session.debounce_task.done():
            session.debounce_task.cancel()
        if session.worker_task and not session.worker_task.done():
            session.worker_task.cancel()

    def _reset_debounce(self, session: Session) -> None:
        if session.debounce_task and not session.debounce_task.done():
            session.debounce_task.cancel()
        session.debounce_task = asyncio.create_task(self._debounce(session))

    async def _debounce(self, session: Session) -> None:
        try:
            await asyncio.sleep(self.settings.queue_timeout)
        except asyncio.CancelledError:
            return
        merged = "；".join(session.pending)
        session.pending.clear()
        if merged:
            await self._start_worker(session, merged)

    async def _start_worker(self, session: Session, merged: str) -> None:
        generation = session.generation
        history = list(session.history)

        async def run() -> None:
            try:
                segments = await self.handler(session.key, merged, history)
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001 - surface as a text segment
                segments = [Segment.text(f"[系统] 生成失败：{exc}")]
            if generation != session.generation:
                return  # superseded by interject/stop
            session.history.append({"role": "user", "content": merged})
            assistant_text = "".join(s.as_text() for s in segments)
            session.history.append({"role": "assistant", "content": assistant_text})
            self.working_memory.push(session.key, "user", merged)
            self.working_memory.push(session.key, "assistant", assistant_text)
            # session_key format: tenant::channel::chat_id (or a bare chat id).
            parts = session.key.split("::")
            if len(parts) >= 3:
                tenant_id, channel, chat_id = parts[0], parts[1], parts[2]
            elif len(parts) == 2:
                tenant_id, channel, chat_id = "default", parts[0], parts[1]
            else:
                tenant_id, channel, chat_id = "default", "web", parts[0]

            if self.repo is not None:
                try:
                    self.repo.save_session(
                        session.key, tenant_id, chat_id, "", channel, chat_id,
                        {"history": session.history},
                    )
                    self.repo.append_message(
                        session.key, "user", [{"type": "text", "data": {"text": merged}}]
                    )
                    self.repo.append_message(
                        session.key, "assistant",
                        [{"type": "text", "data": {"text": assistant_text}}],
                    )
                    if self.episodic_log is not None:
                        self.episodic_log.record_turn(
                            session.key, merged, assistant_text,
                            tenant_id=tenant_id, user_id=chat_id,
                        )
                except Exception:  # persistence must never break the chat loop
                    logging.getLogger(__name__).exception("persist turn failed")
            outbound = OutboundMessage(
                session_key=session.key,
                segments=segments,
                channel=channel,
                chat_id=chat_id,
            )
            for sender in self._senders:
                await sender(outbound)

        session.worker_task = asyncio.create_task(run())

    async def close(self) -> None:
        for session in self._sessions.values():
            for task in (session.debounce_task, session.worker_task):
                if task and not task.done():
                    task.cancel()
