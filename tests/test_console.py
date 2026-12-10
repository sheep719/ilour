"""S1.8 acceptance: console serves settings/chat/logs endpoints."""

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.llm.gateway import ChatResult


class FakeGateway:
    last_usage = {"mode": "fake"}

    async def chat(self, messages):
        return ChatResult(content="控制台正常", model="fake", mode="fake")


def test_console_index_served():
    app = create_app(Settings())
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "聊天" in resp.text and "配置" in resp.text and "日志" in resp.text
        assert "WebSocket" in resp.text or "ws/chat" in resp.text
        assert client.get("/static/index.html").status_code == 200


def test_settings_endpoint_hides_key():
    app = create_app(Settings(llm_api_key="sk-super-secret"))
    with TestClient(app) as client:
        data = client.get("/api/settings").json()
        assert data["llm_api_key"] == "********"
        assert "sk-super-secret" not in client.get("/api/settings").text


def test_settings_update_and_logs():
    app = create_app(Settings())
    with TestClient(app) as client:
        resp = client.post("/api/settings", json={"llm_temperature": 0.3})
        assert resp.status_code == 200
        assert resp.json()["llm_temperature"] == 0.3
        logs = client.get("/api/logs").json()
        assert isinstance(logs, list)


def test_chat_mock_via_console():
    app = create_app(Settings())
    app.state.ec.orchestrator.gateway = FakeGateway()
    with TestClient(app) as client:
        resp = client.post("/api/chat/mock", json={"text": "hi"})
        assert resp.json()["reply"] == "控制台正常"
