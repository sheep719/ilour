"""M10 expression layer: emoji/emoticon selection and segmented send rhythm.

Design 4.6: split reply with ``$``/``\\x1e``, 1-3s / 4-8s pauses, emoji tags,
whole-turn image at the end, and clearing on interruption. This module is
self-authored; no external code reused.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from src.emotion.state import EmotionState
from src.models.message import Segment

EMOJI_BY_EMOTION: dict[str, list[str]] = {
    "joy": ["😊", "✨", "😄"],
    "sad": ["🥺", "💙", "😔"],
    "anger": ["😤", "💢"],
    "fear": ["😨", "🫂"],
    "surprise": ["😮", "❗"],
    "disgust": ["😒", "🙄"],
    "neutral": ["🙂", "💬"],
}

TAG_RE = re.compile(r"\[(emoji|表情):([^\]]+)\]")


@dataclass
class RenderPlan:
    segments: list[Segment]
    delays: list[float]
    finale_image: str | None = None
    cancelled: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


class ExpressionRenderer:
    def __init__(self, expression_images: dict[str, str] | None = None) -> None:
        self.expression_images = expression_images or {}

    def build_plan(
        self,
        text: str,
        emotion: EmotionState,
        delimiters: str = "$",
        rhythm: tuple[float, float] = (1.5, 5.0),
        with_expression: bool = True,
    ) -> RenderPlan:
        """Build a send plan: text segments + per-segment delays + optional image."""
        cleaned = TAG_RE.sub(lambda m: m.group(2), text or "")
        chunks = [c.strip() for c in cleaned.replace("\x1e", delimiters).split(delimiters)]
        chunks = [c for c in chunks if c]
        if not chunks:
            return RenderPlan(segments=[], delays=[])

        segments: list[Segment] = []
        for i, chunk in enumerate(chunks):
            seg_text = chunk
            # Append a mood emoji to the last chunk only (keeps chat natural).
            if i == len(chunks) - 1 and emotion.primary in EMOJI_BY_EMOTION:
                emojis = EMOJI_BY_EMOTION[emotion.primary]
                idx = min(len(emojis) - 1, int(emotion.confidence * len(emojis)))
                seg_text = f"{chunk} {emojis[idx]}"
            segments.append(Segment.text(seg_text))

        # 1-3s within a turn, 4-8s between turns (approximated by rhythm tuple).
        delays = [0.0] + [rhythm[0] if i % 2 else rhythm[1] for i in range(1, len(segments))]

        finale = self.expression_images.get(emotion.primary) if with_expression else None
        return RenderPlan(
            segments=segments,
            delays=delays,
            finale_image=finale,
            meta={"emotion": emotion.primary, "confidence": emotion.confidence},
        )

    async def stream_plan(
        self,
        plan: RenderPlan,
        send: Callable[[Segment], Awaitable[None]],
        cancel_event: asyncio.Event | None = None,
    ) -> RenderPlan:
        """Send segments with delays. If cancel_event is set, stop and clear."""
        for i, (seg, delay) in enumerate(zip(plan.segments, plan.delays)):
            if cancel_event is not None and cancel_event.is_set():
                plan.cancelled = True
                plan.segments = []
                plan.finale_image = None
                return plan
            if delay > 0:
                try:
                    if cancel_event is not None:
                        await asyncio.wait_for(cancel_event.wait(), timeout=delay)
                        # event fired -> cancel
                        plan.cancelled = True
                        plan.segments = []
                        plan.finale_image = None
                        return plan
                    else:
                        await asyncio.sleep(delay)
                except asyncio.TimeoutError:
                    pass  # normal: delay elapsed without cancellation
            await send(seg)

        # Whole-turn expression image is sent only after all text, and only
        # if the turn was not interrupted.
        if plan.finale_image and not plan.cancelled:
            if cancel_event is not None and cancel_event.is_set():
                plan.cancelled = True
            else:
                await send(Segment.image(plan.finale_image))
                plan.finale_image = None
        return plan
