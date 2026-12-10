"""M09 world book: keyword-triggered context injection.

Trigger semantics follow the field meanings common to character-card world-info
formats (keys, order, position, scan_depth, sticky, cooldown, token_budget).
Only the semantics are referenced; implementation is authored here and no
AGPL-licensed code or spec text is included.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.persona.card import PersonaCard, WorldBookEntry


@dataclass
class TriggeredEntry:
    index: int
    entry: WorldBookEntry
    matched_key: str = ""


@dataclass
class BookState:
    """Mutable per-session world-book state."""

    last_trigger: dict[int, int] = field(default_factory=dict)
    sticky_until: dict[int, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"last_trigger": self.last_trigger, "sticky_until": self.sticky_until}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "BookState":
        data = data or {}
        return cls(
            last_trigger={int(k): int(v) for k, v in data.get("last_trigger", {}).items()},
            sticky_until={int(k): int(v) for k, v in data.get("sticky_until", {}).items()},
        )


def _approx_tokens(text: str) -> int:
    """Cheap token estimate: CJK chars ~1 token, ASCII words ~1 token each."""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    ascii_words = len([w for w in text.split() if w and all(ord(c) < 128 for c in w)])
    return cjk + ascii_words


class WorldBook:
    def __init__(self, entries: list[WorldBookEntry] | None = None) -> None:
        self.entries = entries or []

    @classmethod
    def from_card(cls, card: PersonaCard) -> "WorldBook":
        return cls(list(card.character_book))

    def add(self, entry: WorldBookEntry) -> None:
        self.entries.append(entry)

    def trigger(
        self,
        user_text: str,
        history: list[dict[str, str]] | None = None,
        turn_index: int = 0,
        state: BookState | None = None,
    ) -> list[TriggeredEntry]:
        """Find entries triggered by keys in user text or the scan window."""
        history = history or []
        state = state or BookState()
        # scan_depth limits how much recent history is searched.
        deepest = max((e.scan_depth for e in self.entries if e.keys), default=0)
        scan_text = "".join(m["content"] for m in history[-deepest:]) if deepest else ""
        combined = f"{user_text}\n{scan_text}".lower()

        results: list[TriggeredEntry] = []
        for idx, entry in enumerate(self.entries):
            if not entry.keys:
                continue
            # sticky: still active within N turns after last trigger.
            # While sticky is active, cooldown must not suppress the entry.
            sticky_active = (
                entry.sticky > 0
                and idx in state.sticky_until
                and turn_index <= state.sticky_until[idx]
            )
            last = state.last_trigger.get(idx)
            match = next((k for k in entry.keys if k.lower() in combined), None)
            # A fresh keyword hit respects cooldown; sticky-only activation
            # continues through the cooldown window it was triggered in.
            cooling = entry.cooldown and last is not None and turn_index - last < entry.cooldown
            if cooling and match:
                continue
            if match or sticky_active:
                results.append(
                    TriggeredEntry(index=idx, entry=entry, matched_key=match or "")
                )
        # Higher order first (design 4.5).
        results.sort(key=lambda r: r.entry.order, reverse=True)
        return results

    def build_context(
        self,
        user_text: str,
        history: list[dict[str, str]] | None = None,
        turn_index: int = 0,
        state: BookState | None = None,
        token_budget: int = 512,
    ) -> tuple[str, BookState]:
        """Inject triggered entries up to a token budget.

        Returns (context_text, updated_state). Entries with a fresh keyword
        match refresh their sticky window; cooldown blocks re-triggering.
        """
        state = state or BookState()
        triggered = self.trigger(user_text, history, turn_index, state)
        selected: list[str] = []
        used = 0
        for t in triggered:
            entry = t.entry
            need = _approx_tokens(entry.content)
            cap = min(token_budget, entry.token_budget or token_budget)
            if used + need > cap:
                continue
            selected.append(entry.content)
            used += need
            if t.matched_key:
                state.last_trigger[t.index] = turn_index
                if entry.sticky > 0:
                    state.sticky_until[t.index] = turn_index + entry.sticky
        body = "\n\n".join(selected)
        return (f"[世界书]\n{body}" if body else ""), state
