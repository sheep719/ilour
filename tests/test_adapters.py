"""S1.7 acceptance: WebSocket receive + CLI path each work once."""

import asyncio
import pytest
from fastapi.testclient import TestClient

from src.config import Settings
from src.llm.gateway import ChatResult
from src.models.message import OutboundMessage, Segment


class FakeGateway:
    last_usage = {"mode": "fake", "total_tokens": 3}

    async def chat(self, messages):
        return ChatResult(content="回声：" + messages[-1]["content"], model="fake", mode="fake")


def make_app():
    from src.api.app import create_app

    settings = Settings(queue_timeout=0.02)
    app = create_app(settings)
    # Replace the orchestrator gateway with a fake (no real API call).
    app.state.ec.orchestrator.gateway = FakeGateway()
    app.state.ec.gateway = app.state.ec.orchestrator.gateway
    return app


@pytest.mark.asyncio
async def test_web_adapter_to_inbound():
    from src.adapters.web import WebAdapter

    wa = WebAdapter()
    msg = wa.to_inbound("c1", "你好", tenant_id="t1")
    assert msg.channel == "web"
    assert msg.chat_id == "c1"
    assert msg.tenant_id == "t1"
    assert msg.text == "你好"


def test_websocket_chat_round_trip():
    app = make_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/chat?session_id=ws1") as ws:
            ws.send_json({"text": "在吗"})
            data = ws.receive_json()
            assert data["text"] == "回声：在吗"
            assert data["segments"][0]["type"] == "text"


@pytest.mark.asyncio
async def test_cli_adapter_runs_lines_through_session():
    from src.adapters.cli import CliAdapter

    submitted = []

    async def submit(key, text):
        submitted.append((key, text))

    outputs = []
    adapter = CliAdapter(submit, on_output=outputs.append, session_key="cli::cli::local")

    # Simulate output arriving from the session manager.
    await adapter.handle_output(OutboundMessage.from_text("你好", session_key=adapter.session_key))
    assert outputs == ["你好"]

    lines = iter(["第一条\n", "第二条\n", "/quit\n"])

    def fake_readline():
        return next(lines, "")

    import sys

    original = sys.stdin.readline
    sys.stdin.readline = fake_readline
    try:
        await adapter.run()
    finally:
        sys.stdin.readline = original

    assert submitted == [("cli::cli::local", "第一条"), ("cli::cli::local", "第二条")]


def test_rest_health_and_mock():
    app = make_app()
    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        resp = client.post("/api/chat/mock", json={"text": "测试"})
        assert resp.status_code == 200
        assert resp.json()["reply"] == "回声：测试"
