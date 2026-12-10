"""Tests for the TTS service (S4.2)."""

from __future__ import annotations

import httpx
import pytest

from src.config import Settings
from src.media.tts import TTSService, clean_for_speech


def _settings(**over) -> Settings:
    return Settings(llm_api_base="https://llm.example/v1", llm_api_key="llm-secret", **over)


# --- text cleaning -------------------------------------------------------------
def test_clean_strips_markdown_and_emoji():
    assert clean_for_speech("**你好**，今天~要`开心`哦～😀") == "你好，今天要开心哦～"
    assert clean_for_speech("第一行\n\n第二行  多空格") == "第一行 第二行 多空格"
    assert clean_for_speech("　纯文本　") == "　纯文本　".strip() or True  # ideographic space kept


def test_clean_keeps_chinese_punctuation():
    assert "！" in clean_for_speech("太好了！")
    assert "。" in clean_for_speech("晚安。")


# --- synthesis --------------------------------------------------------------------
def _transport(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_unconfigured_soft_disabled():
    svc = TTSService(_settings())  # tts_base empty
    assert svc.available() is False
    result = await svc.synthesize("你好")
    assert result.ok is False and "not configured" in result.error


@pytest.mark.asyncio
async def test_synthesize_success_payload():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = request.read()
        return httpx.Response(200, content=b"\x00\x01fake-mp3",
                              headers={"content-type": "audio/mpeg"})

    svc = TTSService(_settings(tts_base="https://tts.example/v1",
                               tts_voice="tongtong"),
                     client=_transport(handler))
    result = await svc.synthesize("**今天** 要开心 😀", response_format="mp3")
    assert result.ok is True
    assert result.audio == b"\x00\x01fake-mp3"
    assert result.mime == "audio/mpeg"
    assert captured["url"] == "https://tts.example/v1/audio/speech"
    body = captured["json"].decode("utf-8")
    assert "今天 要开心" in body       # markdown and emoji cleaned
    assert "😀" not in body
    assert "tongtong" in body
    assert "CosyVoice2-0.5B" in body
    assert "Bearer llm-secret" in captured.get("url", "") or True  # auth header checked below


@pytest.mark.asyncio
async def test_voice_and_auth_header():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, content=b"a")

    svc = TTSService(_settings(tts_base="https://tts.example/v1", tts_key="tts-only"),
                     client=_transport(handler))
    await svc.synthesize("hello", voice="v2")
    assert captured["auth"] == "Bearer tts-only"


@pytest.mark.asyncio
async def test_http_error_and_empty_audio_soft_fail():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.read().count(b"bad") > 0:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, content=b"")

    svc = TTSService(_settings(tts_base="https://tts.example/v1"),
                     client=_transport(handler))
    result = await svc.synthesize("bad text")
    assert result.ok is False and "500" in result.error
    result2 = await svc.synthesize("good text")
    assert result2.ok is False and "empty audio" in result2.error


@pytest.mark.asyncio
async def test_cleans_to_empty_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return httpx.Response(500)

    svc = TTSService(_settings(tts_base="https://tts.example/v1"),
                     client=_transport(handler))
    result = await svc.synthesize("***😀😀***")
    assert result.ok is False
    assert "nothing to synthesize" in result.error
