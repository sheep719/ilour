"""Tests for the generic protocol adapter (S3.8)."""

from __future__ import annotations

import httpx
import pytest

from src.adapters.generic import SECRET_HEADER, GenericProtocolAdapter
from src.api.routes import build_control_router
from src.models.message import OutboundMessage, Segment


class HandlerSpy:
    def __init__(self) -> None:
        self.messages: list = []

    async def __call__(self, message) -> None:
        self.messages.append(message)


# --- webhook parsing ------------------------------------------------------------
@pytest.mark.asyncio
async def test_valid_webhook_delivers_inbound_message():
    spy = HandlerSpy()
    adapter = GenericProtocolAdapter("s3cret")
    adapter.on_message(spy)
    resp = await adapter.handle_webhook("s3cret", {
        "post_type": "message",
        "message_type": "group",
        "chat_id": "room-9",
        "sender": {"id": "u1", "nickname": "阿明"},
        "message": [{"type": "text", "data": {"text": "大家好"}},
                    "快捷字符串"],
        "time": 1765350000,
    })
    assert resp == {"status": "ok"}
    assert len(spy.messages) == 1
    m = spy.messages[0]
    assert m.channel == "generic"
    assert m.chat_type == "group" and m.chat_id == "room-9"
    assert m.sender == "u1" and m.sender_name == "阿明"
    assert m.text == "大家好快捷字符串"
    assert m.timestamp == 1765350000.0


@pytest.mark.asyncio
async def test_wrong_token_is_unauthorized():
    adapter = GenericProtocolAdapter("s3cret")
    resp = await adapter.handle_webhook("wrong", {"post_type": "message"})
    assert resp == {"status": "unauthorized"}


@pytest.mark.asyncio
async def test_empty_secret_disables_adapter():
    spy = HandlerSpy()
    adapter = GenericProtocolAdapter("")
    adapter.on_message(spy)
    assert adapter.enabled() is False
    resp = await adapter.handle_webhook("anything", {"post_type": "message"})
    assert resp == {"status": "disabled"}
    assert spy.messages == []


@pytest.mark.asyncio
async def test_non_message_events_are_ignored():
    adapter = GenericProtocolAdapter("s3cret")
    resp = await adapter.handle_webhook("s3cret", {"post_type": "heartbeat"})
    assert resp == {"status": "ignored"}


# --- outbound ---------------------------------------------------------------------
@pytest.mark.asyncio
async def test_send_posts_to_configured_url_with_secret():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = request.read()
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    adapter = GenericProtocolAdapter(
        "s3cret", outbound_url="https://relay.example/hook",
        outbound_secret="out-token", client=client,
    )
    msg = OutboundMessage(session_key="t::generic::room-9", channel="generic",
                          chat_id="room-9", segments=[Segment.text("你好呀")])
    await adapter.send(msg)
    assert captured["url"] == "https://relay.example/hook"
    assert captured["headers"].get(SECRET_HEADER.lower()) == "out-token"
    assert b"message_sent" in captured["json"]
    await client.aclose()


@pytest.mark.asyncio
async def test_send_without_url_only_logs(capsys):
    adapter = GenericProtocolAdapter("s3cret")
    msg = OutboundMessage(session_key="k", channel="generic", chat_id="c1",
                          segments=[Segment.text("hi")])
    await adapter.send(msg)  # must not raise


# --- wired through the control router -----------------------------------------------
@pytest.mark.asyncio
async def test_route_delivers_through_stub_state():
    spy = HandlerSpy()
    adapter = GenericProtocolAdapter("tok")
    adapter.on_message(spy)

    class StubState:
        settings = None
        generic_adapter = adapter

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(build_control_router(StubState()))
    with TestClient(app) as client:
        resp = client.post(
            "/api/adapter/generic",
            headers={SECRET_HEADER: "tok"},
            json={"post_type": "message", "message_type": "private",
                  "chat_id": "c1", "sender": {"id": "u"},
                  "message": [{"type": "text", "data": {"text": "hi"}}]},
        )
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert len(spy.messages) == 1
