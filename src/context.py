"""Phase 2 context assembly for the orchestrator (M07/M08/M09)."""

from __future__ import annotations

from typing import Any

from src.memory.l3 import SemanticMemory
from src.memory.l4 import SummaryMemory
from src.persona.card import PersonaCard
from src.persona.worldbook import BookState, WorldBook


class ContextAssembler:
    """Builds extra system-prompt text from persona, world book and memory."""

    def __init__(
        self,
        persona: PersonaCard | None = None,
        semantic: SemanticMemory | None = None,
        summary: SummaryMemory | None = None,
        book_state: BookState | None = None,
    ) -> None:
        self.persona = persona
        self.semantic = semantic
        self.summary = summary
        self.book_state = book_state or BookState()
        self.worldbook = WorldBook.from_card(persona) if persona else None

    def set_persona(self, persona: PersonaCard | None) -> None:
        """Hot-swap persona and its world book without rebuilding the app."""
        self.persona = persona
        self.worldbook = WorldBook.from_card(persona) if persona else None
        self.book_state = BookState()

    async def __call__(self, session_key: str, user_text: str,
                       history: list[dict[str, str]]) -> str:
        parts: list[str] = []

        if self.persona is not None:
            persona_text = self.persona.system_text()
            if persona_text:
                parts.append(f"[角色设定]\n{persona_text}")
            examples = self.persona.example_dialogues[:3]
            if examples:
                parts.append("[对话示例]\n" + "\n".join(examples))

        if self.worldbook is not None and self.worldbook.entries:
            turn_index = len(history) // 2
            ctx, self.book_state = self.worldbook.build_context(
                user_text, history, turn_index=turn_index, state=self.book_state
            )
            if ctx:
                parts.append(ctx)

        # session_key format: tenant::channel::chat_id
        parts_ = session_key.split("::")
        tenant_id = parts_[0] if len(parts_) >= 1 else "default"
        user_id = parts_[2] if len(parts_) >= 3 else "default"
        persona_id = self.persona.id if self.persona else ""

        if self.summary is not None:
            summary_text = self.summary.context(tenant_id, user_id, persona_id)
            if summary_text:
                parts.append(summary_text)

        if self.semantic is not None:
            recalled = self.semantic.context(
                user_text, tenant_id=tenant_id, user_id=user_id, persona_id=persona_id
            )
            if recalled:
                parts.append(recalled)

        return "\n\n".join(parts)
