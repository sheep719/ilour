"""Voice pipeline, S4.3: audio -> transcript -> emotion -> tone hint.

Wires the ASR service (S4.1) into the emotion engine (M10). A voice message
becomes:

  1. transcript via ASR (soft failure keeps the chat loop alive);
  2. emotion classification with ``source="voice"`` persisted into
     ``emotion_events`` — the same ledger as text emotions;
  3. a tone hint consumed by the orchestrator so the reply matches the
     speaker's mood (e.g. negative valence raises the caring register).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.emotion.state import EmotionState, EmotionTracker
from src.media.asr import ASRService

# valence threshold below which replies should switch to the caring register
CARING_VALENCE = -0.2


@dataclass
class VoiceOutcome:
    ok: bool
    text: str = ""
    emotion: EmotionState | None = None
    tone_hint: str = ""  # "" | "caring" | "normal"
    error: str = ""


def tone_for(valence: float) -> str:
    return "caring" if valence <= CARING_VALENCE else "normal"


class VoicePipeline:
    def __init__(self, asr: ASRService, tracker: EmotionTracker) -> None:
        self.asr = asr
        self.tracker = tracker

    async def process(
        self,
        audio: bytes,
        *,
        tenant_id: str,
        user_id: str,
        session_id: str,
        filename: str = "audio.wav",
        language: str = "zh",
    ) -> VoiceOutcome:
        asr_result = await self.asr.transcribe(audio, filename=filename,
                                               language=language)
        if not asr_result.ok:
            return VoiceOutcome(ok=False, error=asr_result.error)
        transcript = asr_result.text
        if not transcript:
            return VoiceOutcome(ok=False, error="empty transcript")

        emotion = self.tracker.update(
            tenant_id, user_id, session_id, transcript, source="voice"
        )
        return VoiceOutcome(
            ok=True,
            text=transcript,
            emotion=emotion,
            tone_hint=tone_for(emotion.valence),
        )
