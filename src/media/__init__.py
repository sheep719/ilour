"""Media services package (Phase 4).

All services speak the OpenAI-compatible protocol against configurable
endpoints (cloud API deployment decision, 2026-12-10); every module degrades
gracefully when unconfigured.
"""

from src.media.asr import ASRResult, ASRService
from src.media.imagegen import ImageGenResult, ImageGenService
from src.media.store import MediaRecord, MediaStore
from src.media.tts import TTSResult, TTSService, clean_for_speech
from src.media.vision import VisionResult, VisionService
from src.media.voice_pipeline import VoiceOutcome, VoicePipeline, tone_for

__all__ = [
    "ASRResult",
    "ASRService",
    "ImageGenResult",
    "ImageGenService",
    "MediaRecord",
    "MediaStore",
    "TTSResult",
    "TTSService",
    "clean_for_speech",
    "VisionResult",
    "VisionService",
    "VoiceOutcome",
    "VoicePipeline",
    "tone_for",
]
