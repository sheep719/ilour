"""Tests for the image generation service (S4.5)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from src.config import Settings
from src.media.imagegen import ImageGenService


def _settings(**over) -> Settings:
    return Settings(llm_api_base="https://llm.example/v1", llm_api_key="llm-secret", **over)


def _transport(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_unconfigured_requires_base_and_model():
    assert ImageGenService(_settings()).available() is False  # both empty
    assert ImageGenService(_settings(imagegen_base="https://ig.example/v1")).available() is False
    assert ImageGenService(
        _settings(imagegen_base="https://ig.example/v1", imagegen_model="wanx")
    ).available() is True


@pytest.mark.asyncio
async def test_generate_url_response():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"data": [{"url": "https://cdn.example/1.png"}]})

    svc = ImageGenService(
        _settings(imagegen_base="https://ig.example/v1", imagegen_model="wanx-v2"),
        client=_transport(handler),
    )
    result = await svc.generate("一只戴围巾的橘猫", size="512x512")
    assert result.ok is True
    assert result.url == "https://cdn.example/1.png"
    assert captured["url"] == "https://ig.example/v1/images/generations"
    assert captured["json"]["prompt"] == "一只戴围巾的橘猫"
    assert captured["json"]["size"] == "512x512"
    assert captured["json"]["model"] == "wanx-v2"


@pytest.mark.asyncio
async def test_generate_b64_response():
    png = b"\x89PNG-fake"
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}]})

    svc = ImageGenService(
        _settings(imagegen_base="https://ig.example/v1", imagegen_model="m"),
        client=_transport(handler),
    )
    result = await svc.generate("a cat")
    assert result.ok is True
    assert result.image == png


@pytest.mark.asyncio
async def test_unconfigured_and_empty_prompt_soft_fail():
    svc = ImageGenService(_settings())
    result = await svc.generate("cat")
    assert result.ok is False and "not configured" in result.error

    svc2 = ImageGenService(
        _settings(imagegen_base="https://ig.example/v1", imagegen_model="m"),
        client=_transport(lambda r: httpx.Response(500)),
    )
    result2 = await svc2.generate("   ")
    assert result2.ok is False and "empty prompt" in result2.error


@pytest.mark.asyncio
async def test_http_error_soft_fail():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="busy")

    svc = ImageGenService(
        _settings(imagegen_base="https://ig.example/v1", imagegen_model="m"),
        client=_transport(handler),
    )
    result = await svc.generate("cat")
    assert result.ok is False and "503" in result.error


@pytest.mark.asyncio
async def test_no_image_in_response_soft_fail():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{}]})

    svc = ImageGenService(
        _settings(imagegen_base="https://ig.example/v1", imagegen_model="m"),
        client=_transport(handler),
    )
    result = await svc.generate("cat")
    assert result.ok is False and "no image" in result.error
