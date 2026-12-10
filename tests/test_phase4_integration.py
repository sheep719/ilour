"""Phase 4 integration: media endpoints through the real app factory."""

from __future__ import annotations

import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings

PNG = b"\x89PNG\r\n\x1a\nfake-image"


def _client(tmp_path, **over) -> TestClient:
    settings = Settings(
        media_dir=str(tmp_path / "media"),
        llm_api_base="https://llm.example/v1", llm_api_key="k",
        **over,
    )
    app = create_app(settings)
    return TestClient(app)


def _mock_asr_on(state, text: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": text})

    state.asr._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    )


def test_voice_endpoint_transcribes_and_feels(tmp_path):
    client = _client(tmp_path, asr_base="https://asr.example/v1")
    _mock_asr_on(client.app.state.ec, "考试没考好，心情很低落")
    resp = client.post("/api/media/voice", json={
        "audio_b64": base64.b64encode(b"audio").decode(),
        "session_key": "default::web::it1", "user_id": "u1",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "低落" in body["text"]
    assert body["tone_hint"] == "caring"
    assert body["emotion"]["primary"]


def test_voice_endpoint_soft_when_unconfigured(tmp_path):
    client = _client(tmp_path)  # asr_base empty
    resp = client.post("/api/media/voice", json={
        "audio_b64": base64.b64encode(b"a").decode(),
    })
    body = resp.json()
    assert body["ok"] is False and "not configured" in body["error"]


def test_tts_endpoint_unconfigured_soft(tmp_path):
    client = _client(tmp_path)
    resp = client.post("/api/media/tts", json={"text": "你好"})
    body = resp.json()
    assert body["ok"] is False and "not configured" in body["error"]


def test_describe_endpoint_with_url(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"text": "一张晚霞照片"}}]})

    client = _client(tmp_path, vision_base="https://vision.example/v1")
    ec = client.app.state.ec
    ec.vision._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    resp = client.post("/api/media/describe", json={
        "image_url": "https://img.example/sunset.jpg"})
    body = resp.json()
    assert body["ok"] is True and "晚霞" in body["description"]


def test_image_endpoint_soft_when_unconfigured(tmp_path):
    client = _client(tmp_path)
    resp = client.post("/api/media/image", json={"prompt": "猫"})
    body = resp.json()
    assert body["ok"] is False and "not configured" in body["error"]


def test_media_list_housekeeping(tmp_path):
    client = _client(tmp_path, media_retention_hours=0)
    store = client.app.state.ec.media_store
    store.save("keep.png", b"data")
    # retention_hours=0 -> everything is expired at prune time
    resp = client.get("/api/media/list")
    assert resp.status_code == 200
    assert resp.json() == []  # expired file pruned during listing
