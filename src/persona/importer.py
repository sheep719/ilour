"""Legacy persona importers: 1.4 avatar.md and 1.5 .krp directory.

Both parsers are authored from the observed file structures and produce the
unified PersonaCard. No source code from the reference repositories is copied.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.persona.card import PersonaCard, WorldBookEntry

# Section aliases observed in 1.4 avatar.md files.
_DESCRIPTION_KEYS = ("角色背景与定位", "角色", "背景", "简介", "经历")
_PERSONA_KEYS = ("性格", "核心性格与情感特质", "输出", "任务", "角色扮演使用说明")
_EXAMPLE_KEYS = ("经典台词", "经典对话", "情景示例", "示例")
_NOTES_KEYS = ("备注", "说明", "输出标点", "标点替换方案")

_HEAD_RE = re.compile(r"^\s*(?:#{1,6}\s*|【)(.+?)(?:】)?\s*$")


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Split markdown into (heading, body) pairs on # headings or 【...】 lines."""
    sections: list[tuple[str, list[str]]] = []
    heading = "正文"
    buffer: list[str] = []
    for line in text.splitlines():
        m = _HEAD_RE.match(line)
        if m:
            if buffer and any(x.strip() for x in buffer):
                sections.append((heading, buffer))
            heading = m.group(1).strip()
            buffer = []
        else:
            buffer.append(line)
    if buffer and any(x.strip() for x in buffer):
        sections.append((heading, buffer))
    return [(h, "\n".join(b).strip()) for h, b in sections]


def _join_group(sections: list[tuple[str, str]], keys: tuple[str, ...]) -> str:
    parts = [body for heading, body in sections if any(k in heading for k in keys) and body]
    return "\n\n".join(parts)


def import_avatar_md(path: str | Path, card_id: str | None = None) -> PersonaCard:
    """Import a 1.4-style avatar.md (free-form headings + 【section】 blocks)."""
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="ignore")
    sections = _split_sections(text)
    folder = path.parent.name
    card = PersonaCard(
        id=card_id or folder or path.stem,
        name=folder or path.stem,
        description=_join_group(sections, _DESCRIPTION_KEYS),
        persona=_join_group(sections, _PERSONA_KEYS),
        example_dialogues=[b for h, b in sections if any(k in h for k in _EXAMPLE_KEYS) and b],
        creator_notes=_join_group(sections, _NOTES_KEYS),
        system_prompt=text.strip(),
        source_format="avatar.md",
    )
    return card


def import_krp(path: str | Path, card_id: str | None = None) -> PersonaCard:
    """Import a 1.5-style .krp directory.

    Expected layout: index.toml (name/description), heart.prompt, reason.prompt,
    expressions/index.json, optional tools/*.py. Missing files are tolerated.
    """
    root = Path(path)
    card_id = card_id or root.name

    def read(name: str) -> str:
        p = root / name
        return p.read_text(encoding="utf-8", errors="ignore") if p.exists() else ""

    # Minimal TOML key extraction without a TOML dependency.
    index_text = read("index.toml")
    meta: dict[str, str] = {}
    for line in index_text.splitlines():
        if "=" in line and not line.strip().startswith("#"):
            key, _, value = line.partition("=")
            meta[key.strip().strip('"\'')] = value.strip().strip('"\'')

    expressions: list[str] = []
    expr_file = root / "expressions" / "index.json"
    if expr_file.exists():
        try:
            data = json.loads(expr_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                expressions = [str(x) for x in data]
            elif isinstance(data, dict):
                expressions = [str(x) for x in data.get("items", [])]
        except (ValueError, OSError):
            expressions = []

    tools_dir = root / "tools"
    tools = sorted(p.name for p in tools_dir.glob("*.py")) if tools_dir.exists() else []

    heart = read("heart.prompt")
    reason = read("reason.prompt")
    system_parts = [p for p in (heart, meta.get("description", "")) if p]

    return PersonaCard(
        id=card_id,
        name=meta.get("name", root.name),
        description=meta.get("description", ""),
        persona=heart,
        scenario=reason,
        system_prompt="\n\n".join(system_parts),
        expressions=expressions,
        tools=tools,
        creator_notes=meta.get("creator", ""),
        source_format="krp",
    )


def import_persona(path: str | Path, card_id: str | None = None) -> PersonaCard:
    """Auto-detect format: .krp directory, avatar.md file, or native JSON."""
    p = Path(path)
    if p.is_dir():
        native = p / "persona.json"
        if native.exists():
            return PersonaCard.from_dict(json.loads(native.read_text(encoding="utf-8")))
        return import_krp(p, card_id)
    if p.suffix.lower() == ".json":
        return PersonaCard.from_dict(json.loads(p.read_text(encoding="utf-8")))
    if p.name.lower() == "avatar.md" or p.suffix.lower() == ".md":
        return import_avatar_md(p, card_id)
    raise ValueError(f"unsupported persona path: {path}")
