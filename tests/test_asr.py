"""Tests for the ASR service (S4.1)."""

from __future__ import annotations

import httpx
import pytest

from src.config import Settings
from src.media.asr import ASRService


def _settings(**over) -> Settings:
    return Settings(
        llm_api_base="https://llm.example/v1", llm_api_key="llm-secret",
        **over,
    )


def _transport(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_unconfigured_service_is_soft_disabled():
    svc = ASRService(_settings())  # asr_base empty
    assert svc.available() is False
    result = await svc.transcribe(b"audio-bytes")
    assert result.ok is False
    assert "not configured" in result.error


@pytest.mark.asyncio
async def test_transcribe_success_multipart_fields():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = request.content
        return httpx.Response(200, json={"text": "  今天有点累  "})

    svc = ASRService(
        _settings(asr_base="https://asr.example/v1"),  # key falls back to LLM key
        client=_transport(handler),
    )
    result = await svc.transcribe(b"wav-bytes", filename="msg.ogg", language="zh")
    assert result.ok is True
    assert result.text == "今天有点累"
    assert captured["url"] == "https://asr.example/v1/audio/transcriptions"
    assert captured["auth"] == "Bearer llm-secret"
    assert b"msg.ogg" in captured["body"]
    assert b"SenseVoiceSmall" in captured["body"]


@pytest.mark.asyncio
async def test_dedicated_key_overrides_llm_key():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"text": "ok"})

    svc = ASRService(
        _settings(asr_base="https://asr.example/v1", asr_key="asr-only"),
        client=_transport(handler),
    )
    await svc.transcribe(b"x")
    assert captured["auth"] == "Bearer asr-only"


@pytest.mark.asyncio
async def test_http_error_is_soft_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limited"})

    svc = ASRService(_settings(asr_base="https://asr.example/v1"),
                     client=_transport(handler))
    result = await svc.transcribe(b"x")
    assert result.ok is False
    assert "429" in result.error


@pytest.mark.asyncio
async def test_network_error_is_soft_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    svc = ASRService(_settings(asr_base="https://asr.example/v1"),
                     client=_transport(handler))
    result = await svc.transcribe(b"x")
    assert result.ok is False
    assert result.error


@pytest.mark.asyncio
async def test_empty_audio_rejected_before_request():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return httpx.Response(500)

    svc = ASRService(_settings(asr_base="https://asr.example/v1"),
                     client=_transport(handler))
    result = await svc.transcribe(b"")
    assert result.ok is False
    assert "empty" in result.error
