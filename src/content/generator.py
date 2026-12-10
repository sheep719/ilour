"""Seven content generators: diary / state / letter / list / pyq / gift / shopping.

Each command maps to a self-authored template with ``{var}`` placeholders,
variable substitution against a context dict, output cleaning, and optional
persistence through the M14 repository. Templates are authored here; only the
command semantics (not the prompt text) are inherited from the reference.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

from src.storage.repository import Repository

PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][\w]*)\}")

# Self-authored templates. Format: (system_instruction, user_template)
TEMPLATES: dict[str, tuple[str, str]] = {
    "diary": (
        "以第一人称写一段今日日记，自然真诚，200字以内。用\\n表示换行。",
        "角色：{avatar_name}\n最近发生：{recent}\n心情：{mood}\n请写日记。",
    ),
    "state": (
        "写一段角色状态栏，包含时间、穿着、心情，用简洁的分行格式。",
        "角色：{avatar_name}\n时间：{date_cn} {time_cn} {weekday_cn}\n当前心情：{mood}",
    ),
    "letter": (
        "以角色口吻写一封给用户的短信，语气亲近自然，150字以内。",
        "角色：{avatar_name}\n想表达：{topic}\n称呼：{user_name}",
    ),
    "list": (
        "列一个简洁的清单，每项一行，用数字编号。",
        "主题：{topic}\n角色：{avatar_name}\n请列清单。",
    ),
    "pyq": (
        "写一条朋友圈短文，口语化、生活感，配一个合适的话题标签。",
        "角色：{avatar_name}\n分享内容：{topic}\n心情：{mood}",
    ),
    "gift": (
        "以角色口吻描述想送的礼物和理由，温暖具体，120字以内。",
        "角色：{avatar_name}\n用户喜好：{preferences}\n场合：{topic}",
    ),
    "shopping": (
        "写一份购物清单，按类别分组，每项一行。",
        "角色：{avatar_name}\n需求：{topic}\n预算：{budget}",
    ),
}

COMMANDS = tuple(TEMPLATES.keys())


class Generator(Protocol):
    async def generate(self, system: str, prompt: str) -> str: ...


@dataclass
class GeneratedContent:
    command: str
    text: str
    created_at: float


class ContentGenerator:
    def __init__(self, generator: Generator, repository: Repository | None = None) -> None:
        self.generator = generator
        self.repo = repository

    @staticmethod
    def render(template: str, context: dict[str, Any]) -> str:
        """Substitute {var} placeholders; unknown vars become empty strings."""
        def repl(match: re.Match[str]) -> str:
            value = context.get(match.group(1), "")
            return str(value) if value is not None else ""
        return PLACEHOLDER_RE.sub(repl, template)

    @staticmethod
    def clean(text: str) -> str:
        """Trim and normalize escaped newlines from model output."""
        text = (text or "").strip()
        text = text.replace("\\n", "\n")
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    async def generate(
        self,
        command: str,
        context: dict[str, Any],
        tenant_id: str = "default",
        user_id: str = "user",
        persist: bool = True,
    ) -> GeneratedContent:
        if command not in TEMPLATES:
            raise ValueError(f"unknown content command: {command}")
        system, template = TEMPLATES[command]
        prompt = self.render(template, context)
        raw = await self.generator.generate(system, prompt)
        content = GeneratedContent(command=command, text=self.clean(raw), created_at=time.time())
        if persist and self.repo is not None:
            self.repo.put_config(
                f"content::{tenant_id}::{user_id}::{command}::{int(content.created_at)}",
                {"text": content.text, "context": context},
            )
            self._index(tenant_id, user_id, {
                "command": command,
                "text": content.text,
                "created_at": content.created_at,
            })
        return content

    def history(self, tenant_id: str, user_id: str, command: str | None = None) -> list[dict[str, Any]]:
        if self.repo is None:
            return []
        prefix = f"content::{tenant_id}::{user_id}::"
        # Repository has no key-prefix query; keep a manifest index.
        manifest = self.repo.get_config(prefix + "index", [])
        if command:
            manifest = [m for m in manifest if m.get("command") == command]
        return manifest

    def _index(self, tenant_id: str, user_id: str, entry: dict[str, Any]) -> None:
        if self.repo is None:
            return
        prefix = f"content::{tenant_id}::{user_id}::index"
        items = list(self.repo.get_config(prefix, []))
        items.append(entry)
        self.repo.put_config(prefix, items[-50:])
