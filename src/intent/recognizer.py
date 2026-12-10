"""Intent recognition (M07).

Two-stage design:
  1. Rule fast-path: high-precision patterns (slash commands, time phrases,
     explicit search verbs) resolve instantly with zero LLM cost.
  2. LLM few-shot fallback: everything else is classified in one constrained
     call (the model must answer with a single keyword); up to 3 attempts,
     then fall back to "chat" — the safest default for a companion bot.

The five classes mirror KouriChat 1.4's recognizers (reminder/search) and
extend them with content-generation and memory-query classes so that all
tool calls go through one decision point.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

Intent = str  # one of INTENTS

INTENTS: tuple[str, ...] = ("chat", "reminder", "search", "content", "memory")

# Slash commands are routed by M03 before this module, but a bare mention of
# the seven content verbs still maps to "content" (e.g. "帮我写一篇日记").
_CONTENT_VERBS = (
    "日记", "状态", "信", "清单", "朋友圈", "礼物", "购物",
    "diary", "state", "letter", "list", "pyq", "gift", "shopping",
)

_SEARCH_VERBS = (
    "搜一下", "搜搜", "查一下", "查询", "搜索", "查查", "网上",
    "最新消息", "新闻", "search", "look up",
)

# Time phrases that strongly suggest a reminder ("X点叫我/提醒我/记得Y").
_TIME_PAT = re.compile(
    r"(?:\d{1,2}\s*[点:：]\s*\d{0,2}|明天|后天|今晚|今天|下午|上午|晚上|凌晨|每小时|每天|每周|\d+\s*(?:分钟|小时|天|周)后)"
)
_REMINDER_PAT = re.compile(
    r"(提醒|叫我|叫我起床|闹钟|定时|到点|记得(?:提醒|叫)|别忘|不要忘|到时候|通知我|remind)"
)

_MEMORY_PAT = re.compile(
    r"(记得吗|你还记得|我(?:之前|以前)(?:说|讲|告诉)过|上次(?:说|聊|提到)|我们(?:之前|上次)|你还知道我)"
)

_FEWSHOT_PROMPT = """你是对话意图分类器。从以下五类中选出唯一最匹配的意图，只输出小写单词本身：
- chat: 普通闲聊、情绪陪伴、提问（默认类别）
- reminder: 设置提醒、闹钟、定时任务（含"提醒我/叫我/每天X点"）
- search: 需要联网查资料、看新闻、查最新消息
- content: 让角色写日记、状态、信、清单、朋友圈、礼物或购物建议
- memory: 询问角色是否记得以前说过的事、查询共同记忆

示例：
用户: 今天好累啊 -> chat
用户: 明天早上8点提醒我开会 -> reminder
用户: 帮我搜一下最近的演唱会 -> search
用户: 写一篇今天的心情日记吧 -> content
用户: 你还记得我说过喜欢什么电影吗 -> memory
用户: {text} ->"""


@dataclass
class IntentResult:
    intent: Intent
    confidence: float  # 1.0 = rule hit, else LLM judge scaled 0..1
    via: str  # "rule" or "llm"


class IntentRecognizer:
    """Classify user text into one of INTENTS."""

    def __init__(self, gateway=None, max_llm_attempts: int = 3) -> None:
        self.gateway = gateway
        self.max_llm_attempts = max(1, max_llm_attempts)

    # --- rule fast path ---------------------------------------------------
    def classify_by_rule(self, text: str) -> Intent | None:
        t = text.strip().lower()
        if not t:
            return "chat"
        lowered = text.strip()

        if _REMINDER_PAT.search(lowered) and _TIME_PAT.search(lowered):
            return "reminder"
        if any(v in lowered for v in _SEARCH_VERBS):
            return "search"
        if any(v in lowered for v in _CONTENT_VERBS) and (
            "写" in lowered or "生成" in lowered or "帮我" in lowered or "来一" in lowered
        ):
            return "content"
        if _MEMORY_PAT.search(lowered):
            return "memory"
        return None

    # --- full pipeline ----------------------------------------------------
    async def recognize(self, text: str) -> IntentResult:
        rule = self.classify_by_rule(text)
        if rule is not None:
            return IntentResult(intent=rule, confidence=1.0, via="rule")
        return await self._classify_by_llm(text)

    async def _classify_by_llm(self, text: str) -> IntentResult:
        if self.gateway is None:
            return IntentResult(intent="chat", confidence=0.0, via="llm")
        messages = [
            {"role": "system", "content": _FEWSHOT_PROMPT.format(text=text.strip()[:200])},
            {"role": "user", "content": text.strip()[:200]},
        ]
        for _ in range(self.max_llm_attempts):
            try:
                result = await self.gateway.chat(messages)
            except Exception:
                continue
            answer = (result.text or "").strip().lower()
            match = next((i for i in INTENTS if i in answer), None)
            if match is not None:
                return IntentResult(intent=match, confidence=0.8, via="llm")
        # Unreachable/failed classification: safest fallback for a companion.
        return IntentResult(intent="chat", confidence=0.0, via="llm")
