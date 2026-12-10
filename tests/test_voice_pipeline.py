"""Tests for the voice pipeline (S4.3)."""

from __future__ import annotations

import httpx

import pytest

from src.config import Settings
from src.emotion.state import StoredEmotionTracker
from src.media.asr import ASRService
from src.media.voice_pipeline import VoiceOutcome, VoicePipeline, tone_for
from src.storage.repository import SQLiteRepository


def _asr_with(text: str) -> ASRService:
    def handler(request: httpx.Request) -> httpx.Response:
        if text:
            return httpx.Response(200, json={"text": text})
        return httpx.Response(200, json={"text": ""})

    settings = Settings(llm_api_base="https://x/v1", llm_api_key="k",
                        asr_base="https://asr.example/v1")
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ASRService(settings, client=client)


class FakeTracker:
    def __init__(self, valence: float) -> None:
        self.valence = valence
        self.updates: list[tuple[str, str, str, str, str]] = []

    def update(self, tenant_id, user_id, session_id, text, source="text"):
        from src.emotion.state import EmotionState

        self.updates.append((tenant_id, user_id, session_id, text, source))
        return EmotionState(primary="sad" if self.valence < 0 else "joy",
                            valence=self.valence)


@pytest.mark.asyncio
async def test_voice_message_produces_transcript_emotion_and_tone(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "vp.db"))
    tracker = StoredEmotionTracker(repo)
    pipeline = VoicePipeline(_asr_with("我今天被领导批评了，特别委屈"), tracker)

    outcome = await pipeline.process(
        b"audio", tenant_id="t", user_id="u", session_id="s", filename="a.wav"
    )
    assert outcome.ok is True
    assert "批评" in outcome.text
    assert outcome.emotion is not None
    assert outcome.tone_hint == "caring"  # negative valence switches register

    events = repo.get_emotions("s", "t", "u")
    assert events and events[-1]["source"] == "voice"
    repo.close()


@pytest.mark.asyncio
async def test_positive_voice_keeps_normal_tone(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "vp2.db"))
    pipeline = VoicePipeline(_asr_with("今天升职了超开心！"), StoredEmotionTracker(repo))
    outcome = await pipeline.process(b"a", tenant_id="t", user_id="u", session_id="s")
    assert outcome.tone_hint == "normal"
    repo.close()


@pytest.mark.asyncio
async def test_asr_failure_is_soft(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "vp3.db"))
    broken = ASRService(Settings(llm_api_base="x"))  # not configured
    pipeline = VoicePipeline(broken, StoredEmotionTracker(repo))
    outcome = await pipeline.process(b"a", tenant_id="t", user_id="u", session_id="s")
    assert outcome.ok is False
    assert "not configured" in outcome.error
    repo.close()


@pytest.mark.asyncio
async def test_empty_transcript_is_soft():
    pipeline = VoicePipeline(_asr_with(""), FakeTracker(0.5))
    outcome = await pipeline.process(b"a", tenant_id="t", user_id="u", session_id="s")
    assert outcome.ok is False
    assert "empty transcript" in outcome.error


def test_tone_thresholds():
    assert tone_for(-0.8) == "caring"
    assert tone_for(-0.2) == "caring"   # inclusive threshold
    assert tone_for(0.0) == "normal"
    assert tone_for(0.9) == "normal"
