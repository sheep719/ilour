"""Group chat coordination (M03/S3.6).

Responsibilities, mirroring 1.4's group behaviour but re-implemented:

  * **Trigger rules**: the bot only answers when addressed — @ 提到、包含角色
    名，或以问号结尾的公开提问（可配置）。
  * **Speaker order**: several personas may live in one group; a mentioned
    persona answers first, the rest follow in registration order (weighted
    round-robin semantics borrowed from AG2's group-chat speaker selection —
    functional equivalent, own implementation).
  * **Interrupt**: a newer group message while a turn is composing cancels
    the in-flight turn (interjection), like 1.5's abort semantics.
  * **Isolation**: group sessions use `...::group::<gid>` keys, so group
    history and memories never leak into private chats (verified by tests
    through the real L3/L4 stores).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from src.models.message import InboundMessage


@dataclass
class GroupTurn:
    """A composing group answer; can be interrupted by a newer message."""

    session_key: str
    persona: str
    task: asyncio.Task | None = field(default=None, repr=False)

    def interrupt(self) -> bool:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            return True
        return False


class GroupCoordinator:
    def __init__(
        self,
        *,
        bot_names: list[str],
        personas: list[str],
        answer_open_questions: bool = True,
    ) -> None:
        self.bot_names = [n.lower() for n in bot_names]
        self.personas = list(personas)
        self.answer_open_questions = answer_open_questions
        self._active: dict[str, GroupTurn] = {}

    # --- trigger ------------------------------------------------------------
    def mentions(self, message: InboundMessage) -> list[str]:
        """Which personas were mentioned in this message (@-segment or name)."""
        text = message.text.lower()
        at_names = [str(s.data.get("name", "")).lower()
                    for s in message.segments if s.type == "at"]
        return [p for p in self.personas
                if p.lower() in at_names or p.lower() in text]

    def should_respond(self, message: InboundMessage) -> bool:
        text = message.text
        if self.mentions(message):
            return True
        if any(name in text.lower() for name in self.bot_names):
            return True
        return self.answer_open_questions and text.rstrip().endswith(("？", "?"))

    # --- speaker order --------------------------------------------------------
    def select_speakers(self, mentions: list[str]) -> list[str]:
        mentioned_first = [p for p in self.personas if p in mentions]
        rest = [p for p in self.personas if p not in mentions]
        return mentioned_first + rest

    # --- keys -------------------------------------------------------------------
    @staticmethod
    def group_session_key(tenant_id: str, group_id: str, persona: str = "") -> str:
        base = f"{tenant_id}::group::{group_id}"
        return f"{base}::{persona}" if persona else base

    # --- interrupt ---------------------------------------------------------------
    def begin_turn(self, session_key: str, persona: str) -> GroupTurn:
        # a newer message interrupts the in-flight answer in the same group
        previous = self._active.get(session_key)
        if previous is not None:
            previous.interrupt()
        turn = GroupTurn(session_key=session_key, persona=persona)
        self._active[session_key] = turn
        return turn

    def end_turn(self, turn: GroupTurn) -> None:
        current = self._active.get(turn.session_key)
        if current is turn:
            self._active.pop(turn.session_key, None)
