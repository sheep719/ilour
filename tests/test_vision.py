"""Tests for the vision service (S4.4)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from src.config import Settings
from src.media.vision import DEFAULT_PROMPT, VisionService


def _settings(**over) -> Settings:
    return Settings(llm_api_base="https://llm.example/v1", llm_api_key="llm-secret", **over)


def _transport(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


PNG_HEADER = b"\x89PNG\r\n\x1a\n"


@pytest.mark.asyncio
async def test_unconfigured_soft_disabled():
    svc = VisionService(_settings())  # vision_base empty
    assert svc.available() is False
    result = await svc.describe(b"img")
    assert result.ok is False and "not configured" in result.error


@pytest.mark.asyncio
async def test_describe_bytes_builds_data_url_and_payload():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={
            "choices": [{"message": {"text": " 一只橘猫趴在窗台上晒太阳 "}}],
        })

    svc = VisionService(_settings(vision_base="https://vision.example/v1"),
                        client=_transport(handler))
    result = await svc.describe(PNG_HEADER + b"rest", max_tokens=120)
    assert result.ok is True
    assert result.description == "一只橘猫趴在窗台上晒太阳"

    body = captured["json"]
    assert body["model"] == "qwen-vl-max"
    content = body["messages"][0]["content"]
    assert content[0]["text"] == DEFAULT_PROMPT
    url = content[1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == PNG_HEADER + b"rest"


@pytest.mark.asyncio
async def test_describe_url_passthrough_and_question():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"text": "有人物"}}]})

    svc = VisionService(_settings(vision_base="https://vision.example/v1"),
                        client=_transport(handler))
    await svc.describe("https://img.example/1.jpg", "图里有谁？")
    content = captured["json"]["messages"][0]["content"]
    assert content[0]["text"] == "图里有谁？"
    assert content[1]["image_url"]["url"] == "https://img.example/1.jpg"


@pytest.mark.asyncio
async def test_oversized_inline_image_rejected_before_request():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return httpx.Response(500)

    svc = VisionService(_settings(vision_base="https://vision.example/v1"),
                        client=_transport(handler))
    result = await svc.describe(b"x" * (8 * 1024 * 1024 + 1))
    assert result.ok is False and "too large" in result.error


@pytest.mark.asyncio
async def test_http_error_soft_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    svc = VisionService(_settings(vision_base="https://vision.example/v1"),
                        client=_transport(handler))
    result = await svc.describe(b"img")
    assert result.ok is False and "403" in result.error


@pytest.mark.asyncio
async def test_empty_description_soft_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"text": ""}}]})

    svc = VisionService(_settings(vision_base="https://vision.example/v1"),
                        client=_transport(handler))
    result = await svc.describe(b"img")
    assert result.ok is False and "empty" in result.error
