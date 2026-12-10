"""M10 emotion state: text classification, VAD, LLM self-report fusion.

Two sources are combined here (design 4.6):
  1. Rule-based category counting over a small Chinese emotion lexicon
     (counting semantics informed by cntext's category-count approach; no code copied)
  2. LLM self-report via a ``note_emotion`` tool call

The normalization helper below is reused from VADER (MIT) and registered in
THIRD_PARTY.md with its license text under third_party/licenses/.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Protocol

from src.storage.repository import Repository


# --- reused from cjhutto/vaderSentiment (MIT), normalize() -----------------
# Copyright (c) 2016 C.J. Hutto. See THIRD_PARTY.md and
# third_party/licenses/vaderSentiment-MIT.txt for license and attribution.
def vader_normalize(score: float, alpha: float = 15.0) -> float:
    """Normalize a score into [-1, 1] with VADER's alpha attenuation."""
    norm_score = score / math.sqrt((score * score) + alpha)
    if norm_score < -1.0:
        return -1.0
    if norm_score > 1.0:
        return 1.0
    return norm_score
# --- end reused snippet -----------------------------------------------------


# Self-authored lexicon: small, high-frequency Chinese emotion words.
EMOTION_LEXICON: dict[str, list[str]] = {
    "joy": ["开心", "高兴", "快乐", "高兴", "愉快", "兴奋", "喜欢", "太好了", "哈哈", "笑"],
    "sad": ["难过", "伤心", "失落", "委屈", "哭", "想念", "孤单", "孤独", "难受",
            "低落", "沮丧", "郁闷", "疲惫", "崩溃", "绝望", "emo"],
    "anger": ["生气", "愤怒", "讨厌", "烦", "可恶", "气死", "不满"],
    "fear": ["害怕", "担心", "焦虑", "紧张", "恐惧", "不安"],
    "surprise": ["惊讶", "震惊", "居然", "没想到", " wow ", "惊喜"],
    "disgust": ["恶心", "厌恶", "反感", "烦人"],
}

# VAD reference centroids (valence, arousal, dominance) per category.
VAD_CENTROIDS: dict[str, tuple[float, float, float]] = {
    "joy": (0.8, 0.6, 0.6),
    "sad": (-0.7, 0.3, 0.3),
    "anger": (-0.6, 0.8, 0.7),
    "fear": (-0.6, 0.7, 0.2),
    "surprise": (0.2, 0.8, 0.4),
    "disgust": (-0.7, 0.5, 0.4),
    "neutral": (0.0, 0.3, 0.5),
}

EMOTION_LABELS = set(EMOTION_LEXICON) | {"neutral"}


@dataclass
class EmotionState:
    primary: str = "neutral"
    valence: float = 0.0
    arousal: float = 0.3
    dominance: float = 0.5
    confidence: float = 0.0

    def to_vad(self) -> dict[str, float]:
        return {"valence": self.valence, "arousal": self.arousal, "dominance": self.dominance}

    def to_dict(self) -> dict[str, Any]:
        return {"primary": self.primary, **self.to_vad(), "confidence": self.confidence}


def classify_text(text: str) -> EmotionState:
    """Rule-based emotion classification with VADER-normalized intensity."""
    lowered = text.lower()
    counts: dict[str, int] = {}
    for label, words in EMOTION_LEXICON.items():
        counts[label] = sum(lowered.count(w.lower()) for w in words)
    total = sum(counts.values())
    if total == 0:
        return EmotionState()
    primary = max(counts, key=lambda k: counts[k])
    intensity = vader_normalize(float(counts[primary] * 3))
    v, a, d = VAD_CENTROIDS[primary]
    return EmotionState(
        primary=primary,
        valence=round(v * (0.5 + intensity * 0.5), 3),
        arousal=round(a * (0.5 + intensity * 0.5), 3),
        dominance=round(d, 3),
        confidence=round(min(1.0, intensity), 3),
    )


def parse_self_report(content: str) -> EmotionState | None:
    """Parse a ``note_emotion`` tool output like ``{"emotion": "joy", "vad": [...]}``."""
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except (ValueError, TypeError):
        return None
    label = str(data.get("emotion", "neutral")).lower()
    if label not in EMOTION_LABELS:
        label = "neutral"
    vad = data.get("vad") or [0.0, 0.3, 0.5]
    try:
        v, a, d = (float(x) for x in vad[:3])
    except (TypeError, ValueError):
        v, a, d = 0.0, 0.3, 0.5
    return EmotionState(label, round(v, 3), round(a, 3), round(d, 3), 0.6)


class EmotionTracker(Protocol):
    def update(self, tenant_id: str, user_id: str, session_id: str,
               text: str, source: str = "text") -> EmotionState: ...


class StoredEmotionTracker:
    """Fuses rule-based and LLM self-report signals; persists emotion_events."""

    def __init__(self, repository: Repository) -> None:
        self.repo = repository

    def update(
        self,
        tenant_id: str,
        user_id: str,
        session_id: str,
        text: str,
        source: str = "text",
        self_report: EmotionState | None = None,
    ) -> EmotionState:
        rule_state = classify_text(text)
        if self_report is not None:
            # Fusion: LLM self-report weighs 0.6, rule signal 0.4.
            state = EmotionState(
                primary=self_report.primary if self_report.confidence >= rule_state.confidence else rule_state.primary,
                valence=round(0.6 * self_report.valence + 0.4 * rule_state.valence, 3),
                arousal=round(0.6 * self_report.arousal + 0.4 * rule_state.arousal, 3),
                dominance=round(0.6 * self_report.dominance + 0.4 * rule_state.dominance, 3),
                confidence=round(0.6 * self_report.confidence + 0.4 * rule_state.confidence, 3),
            )
        else:
            state = rule_state
        self._persist(tenant_id, user_id, session_id, source, state)
        return state

    def _persist(self, tenant_id: str, user_id: str, session_id: str,
                 source: str, state: EmotionState) -> None:
        self.repo.append_emotion(
            session_id, tenant_id, user_id, source, state.primary,
            state.to_vad(), state.confidence,
        )

    def history(self, session_id: str | None = None,
                tenant_id: str | None = None,
                user_id: str | None = None,
                limit: int | None = None) -> list[dict[str, Any]]:
        return self.repo.get_emotions(session_id, tenant_id, user_id, limit)
