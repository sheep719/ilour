"""Proactive messaging (M11/S3.4).

Periodically sends unprompted greetings to known sessions — the "she talks
first" behaviour. Design points, all driven by 1.4's intent but re-implemented:

  * shares the same delivery channel as reminders (one `deliver` callback);
  * honours quiet hours (never wakes the user at night);
  * randomized interval with jitter so it doesn't feel like a cron job;
  * fully optional: disabled by default and per-tenant kill switch;
  * message text comes from the LLM when available, template otherwise.
"""

from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.llm.gateway import LLMGateway
from src.reminder.scheduler import is_quiet

logger = logging.getLogger(__name__)

DeliverFn = Callable[[str, str], Awaitable[None]]

GREETING_TEMPLATE = "在忙吗？我刚看到一些有趣的东西，想跟你聊聊～"
_GREETING_PROMPT = (
    "你是用户的情感陪伴者。现在没有用户消息，请你主动说一句简短自然的问候，"
    "30 字以内，像朋友随口打招呼，不要列要点，不要自报身份。"
)


class ProactiveManager:
    def __init__(
        self,
        deliver: DeliverFn,
        *,
        sessions_provider: Callable[[], list[str]],
        enabled: bool = False,
        min_interval: float = 3600.0,
        max_interval: float = 14400.0,
        quiet_start: int = 23,
        quiet_end: int = 8,
        gateway: LLMGateway | None = None,
        disabled_sessions: set[str] | None = None,
    ) -> None:
        self.deliver = deliver
        self.sessions_provider = sessions_provider
        self.enabled = enabled
        self.min_interval = min_interval
        self.max_interval = max_interval
        self.quiet_start = quiet_start
        self.quiet_end = quiet_end
        self.gateway = gateway
        self.disabled_sessions = disabled_sessions or set()
        self._scheduler = AsyncIOScheduler()

    # --- lifecycle ------------------------------------------------------------
    def start(self) -> None:
        if not self.enabled:
            logger.info("proactive messaging disabled; manager idle")
            return
        self._schedule_next()
        self._scheduler.start()

    async def shutdown(self) -> None:
        try:
            self._scheduler.shutdown(wait=False)
        except Exception:
            pass  # never started

    def _schedule_next(self) -> None:
        delay = random.uniform(self.min_interval, self.max_interval)
        try:
            self._scheduler.add_job(self._tick, "date", run_date=_run_date(delay))
        except Exception:
            pass  # scheduler not running (e.g. unit test invoking _tick directly)

    # --- tick -------------------------------------------------------------------
    async def _tick(self) -> None:
        self._schedule_next()  # always keep the cycle going
        if is_quiet(datetime.now(), self.quiet_start, self.quiet_end):
            logger.debug("proactive tick skipped (quiet hours)")
            return
        candidates = [
            s for s in self.sessions_provider()
            if s not in self.disabled_sessions
        ]
        if not candidates:
            return
        target = random.choice(candidates)
        message = await self._compose()
        try:
            await self.deliver(target, message)
        except Exception:
            logger.exception("proactive delivery to %s failed", target)

    async def _compose(self) -> str:
        if self.gateway is not None:
            try:
                result = await self.gateway.chat(
                    [{"role": "user", "content": _GREETING_PROMPT}]
                )
                text = (result.text or "").strip()
                if text:
                    return text[:120]
            except Exception:
                logger.exception("proactive greeting LLM call failed; using template")
        return GREETING_TEMPLATE


def _run_date(delay: float) -> datetime:
    return datetime.now() + timedelta(seconds=delay)
