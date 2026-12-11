"""M09 PersonaCard schema and JSON persistence.

Field semantics follow common character-card conventions (description, persona,
scenario, example dialogues, character book) but the schema is authored here;
no external spec text or code is copied.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


class WorldBookEntry(BaseModel):
    keys: list[str] = Field(default_factory=list)
    content: str = ""
    order: int = 0
    position: Literal["before", "after"] = "before"
    scan_depth: int = 4
    sticky: int = 0
    cooldown: int = 0
    token_budget: int = 0
    vectorized: bool = False


class PersonaCard(BaseModel):
    id: str
    name: str = ""
    description: str = ""
    persona: str = ""
    scenario: str = ""
    system_prompt: str = ""
    post_history_instructions: str = ""
    example_dialogues: list[str] = Field(default_factory=list)
    character_book: list[WorldBookEntry] = Field(default_factory=list)
    expressions: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    creator_notes: str = ""
    spec_version: str = "1.0"
    source_format: str = "native"

    def system_text(self) -> str:
        """Compose the persona portion of the system prompt."""
        parts = [p for p in (self.system_prompt, self.description, self.persona, self.scenario) if p]
        return "\n\n".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PersonaCard":
        return cls.model_validate(data)


def with_worldbook_entries(card: PersonaCard, entries: list[dict[str, Any]]) -> PersonaCard:
    """Merge editable world-book rows into a card for prompt assembly."""
    if not entries:
        return card
    card.character_book = [
        WorldBookEntry(
            keys=e.get("keys", []), content=e.get("content", ""),
            order=e.get("order_no", 0), position=e.get("position", "before"),
            scan_depth=e.get("scan_depth", 4), sticky=e.get("sticky", 0),
            cooldown=e.get("cooldown", 0), token_budget=e.get("token_budget", 0),
            vectorized=e.get("vectorized", False),
        )
        for e in entries
    ]
    return card


def save_persona(card: PersonaCard, directory: str | Path) -> Path:
    """Save a card as persona.json under ``directory``."""
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    target = path / "persona.json"
    target.write_text(json.dumps(card.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_persona(directory_or_file: str | Path) -> PersonaCard:
    """Load a card from a directory (persona.json) or a JSON file."""
    path = Path(directory_or_file)
    if path.is_dir():
        path = path / "persona.json"
    return PersonaCard.from_dict(json.loads(path.read_text(encoding="utf-8")))
