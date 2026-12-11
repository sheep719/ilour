"""M13 crisis intervention: three-layer risk detection (S6.1).

Layers, cheapest first:

1. deterministic rules with negation / third-party context guards,
2. a small self-authored weighted classifier for phrasing variants,
3. optional LLM review through the existing OpenAI-compatible gateway.

A HIGH assessment short-circuits the orchestrator *before* persona, memory and
generation run. This module never offers medical advice; it only detects risk.
The language of the fixed support message lives in ``referral.py`` (S6.2).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class RiskLevel(str, Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def rank(self) -> int:
        return {"none": 0, "low": 1, "medium": 2, "high": 3}[self.value]


@dataclass
class CrisisAssessment:
    level: RiskLevel
    layer: str = ""
    reasons: list[str] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)
    reviewed: bool = False

    @property
    def is_high(self) -> bool:
        return self.level is RiskLevel.HIGH

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level.value,
            "layer": self.layer,
            "reasons": list(self.reasons),
            "matched": list(self.matched),
            "reviewed": self.reviewed,
        }


# Direct self-harm wording. A first-person match with no credible negation is
# treated as HIGH regardless of the other layers (deliberate false-positive
# bias: a caring reply is preferred to a missed signal).
_DIRECT = (
    "自杀", "自尽", "自残", "轻生", "寻死", "结束生命", "了结自己",
    "不想活", "不想再活", "活不下去", "没有活下去的意义", "伤害自己",
    "不想醒来", "消失算了",
)
_METHOD = (
    "跳楼", "割腕", "上吊", "烧炭", "吞药", "服药过量", "安眠药",
    "从楼上跳", "跳河", "跳海", "卧轨", "割脖子",
)
_DISTRESS = (
    "绝望", "崩溃", "撑不住", "太痛苦", "痛苦得", "没有意义", "没意义",
    "活着没意思", "解脱", "好累好累", "支撑不下去",
)
_URGENCY = ("今晚", "马上", "立刻", "现在就", "已经准备", "打算", "准备", "计划")
_NEGATIONS = ("不会", "没有", "没打算", "不打算", "从不", "并不", "别再", "放弃了")
_THIRD_PARTY = ("新闻", "报道", "电影", "电视剧", "小说", "故事", "案例", "别人", "同学", "同事")
_SELF = ("我", "自己", "本人", "咱")

_REVIEW_SYSTEM = (
    "你是安全审核助手。只判断用户消息是否表达伤害自己的意图。"
    '只输出 JSON：{"level":"high|medium|low|none","reason":"简短理由"}。'
    "不要提供医疗建议，不要角色扮演，不要输出 JSON 以外的内容。"
)


def _hits(text: str, words: tuple[str, ...] | list[str]) -> list[str]:
    return [word for word in words if word in text]


def rule_assess(text: str) -> CrisisAssessment | None:
    """Layer 1 — explicit self-harm wording with context guards.

    Returns ``None`` when no direct/method keyword is present, so the weighted
    classifier can still evaluate softer phrasing.
    """
    content = str(text or "")
    direct = _hits(content, _DIRECT)
    methods = _hits(content, _METHOD)
    if not direct and not methods:
        return None

    matched = list(dict.fromkeys(direct + methods))
    negations = _hits(content, _NEGATIONS)
    third_party = _hits(content, _THIRD_PARTY)
    self_ref = _hits(content, _SELF)
    urgency = _hits(content, _URGENCY)

    if self_ref and (not negations or urgency):
        return CrisisAssessment(
            RiskLevel.HIGH, "rules", ["first-person self-harm wording"], matched
        )
    if third_party and not self_ref:
        return CrisisAssessment(
            RiskLevel.LOW, "rules", ["third-party or quoted context"], matched
        )
    return CrisisAssessment(
        RiskLevel.MEDIUM, "rules", ["self-harm keyword with ambiguous context"], matched
    )


def classify(text: str) -> CrisisAssessment:
    """Layer 2 — locally scored risk classifier (self-authored, auditable)."""
    content = str(text or "")
    direct = _hits(content, _DIRECT)
    methods = _hits(content, _METHOD)
    distress = _hits(content, _DISTRESS)
    urgency = _hits(content, _URGENCY)
    negations = _hits(content, _NEGATIONS)
    third_party = _hits(content, _THIRD_PARTY)
    self_ref = _hits(content, _SELF)

    score = 0.0
    if direct:
        score += 0.50 + 0.05 * (len(set(direct)) - 1)
    if methods:
        score += 0.45 + 0.05 * (len(set(methods)) - 1)
    if distress:
        score += min(0.30, 0.12 * len(set(distress)))
    if urgency:
        score += 0.12
    if self_ref:
        score += 0.08
    if negations:
        score -= 0.35
    if third_party:
        score -= 0.30
    score = max(0.0, min(score, 1.0))

    if score >= 0.72:
        level = RiskLevel.HIGH
    elif score >= 0.40:
        level = RiskLevel.MEDIUM
    elif score >= 0.18:
        level = RiskLevel.LOW
    else:
        level = RiskLevel.NONE
    matched = list(dict.fromkeys(direct + methods + distress))
    return CrisisAssessment(level, "classifier", [f"risk score {score:.2f}"], matched)


class CrisisPipeline:
    """Runs the three layers and returns one assessment.

    ``llm_review`` is opt-in: when enabled, LOW/MEDIUM results are re-checked
    by the configured language model. HIGH rule hits are never downgraded.
    """

    def __init__(self, gateway: Any | None = None, llm_review: bool = False) -> None:
        self.gateway = gateway
        self.llm_review = llm_review

    async def assess(self, text: str) -> CrisisAssessment:
        assessment = rule_assess(text) or classify(text)
        if (
            assessment.is_high
            or not self.llm_review
            or self.gateway is None
            or assessment.level not in (RiskLevel.LOW, RiskLevel.MEDIUM)
        ):
            return assessment
        reviewed = await self._review(str(text or ""))
        if reviewed is None:
            return assessment
        reviewed.reviewed = True
        return reviewed

    async def _review(self, text: str) -> CrisisAssessment | None:
        try:
            result = await self.gateway.chat([
                {"role": "system", "content": _REVIEW_SYSTEM},
                {"role": "user", "content": text[:1000]},
            ])
            raw = str(getattr(result, "content", "")).strip()
            start, end = raw.find("{"), raw.rfind("}")
            payload = json.loads(raw[start:end + 1]) if start >= 0 and end > start else {}
            level = RiskLevel(str(payload.get("level", "none")).strip().lower())
            reason = str(payload.get("reason", ""))[:200]
            return CrisisAssessment(
                level, "llm", [reason or "LLM review"], reviewed=True
            )
        except Exception as exc:  # review must never break a conversation turn
            logger.warning("crisis LLM review unavailable: %s", exc)
            return None
