"""Phase 7 acceptance: standalone PWA client, chat UI and offline reconnect."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from src.adapters.web import WebAdapter
from src.api.app import create_app
from src.config import Settings
from src.llm.gateway import ChatResult


class CountingGateway:
    last_usage = {"mode": "fake", "total_tokens": 11}

    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, messages):
        self.calls += 1
        return ChatResult(content="你好呀", model="fake", mode="fake")


# --- S7.1 PWA shell --------------------------------------------------------
def test_manifest_installable():
    app = create_app(Settings())
    with TestClient(app) as client:
        resp = client.get("/manifest.webmanifest")
        assert resp.status_code == 200
        assert "manifest" in resp.headers["content-type"]
        data = json.loads(resp.text)
        assert data["name"] and data["short_name"]
        assert data["start_url"] == "/client"
        assert data["display"] in ("standalone", "fullscreen", "minimal-ui")
        assert data["icons"] and all("src" in i for i in data["icons"])


def test_service_worker_and_icon():
    app = create_app(Settings())
    with TestClient(app) as client:
        sw = client.get("/sw.js")
        assert sw.status_code == 200
        assert "application/javascript" in sw.headers["content-type"]
        assert sw.headers.get("service-worker-allowed") == "/"
        for token in ("install", "activate", "fetch", "ilour-shell"):
            assert token in sw.text
        icon = client.get("/icon.svg")
        assert icon.status_code == 200
        assert "svg" in icon.headers["content-type"]


# --- S7.2 standalone chat UI ----------------------------------------------
def test_client_page_and_assets():
    app = create_app(Settings())
    with TestClient(app) as client:
        page = client.get("/client")
        assert page.status_code == 200
        for token in ("会话", "角色", "发送", "client.js", "manifest.webmanifest"):
            assert token in page.text
        assert client.get("/static/client.js").status_code == 200
        assert client.get("/static/client.css").status_code == 200


def test_persona_api_for_switching():
    app = create_app(Settings())
    with TestClient(app) as client:
        resp = client.post("/api/personas", json={
            "id": "pwa-hero", "name": "伙伴", "version": "1.0", "description": "d",
        })
        assert resp.status_code == 200
        rows = client.get("/api/personas").json()
        assert any(r["id"] == "pwa-hero" for r in rows)
        activated = client.post("/api/personas/pwa-hero/activate")
        assert activated.status_code == 200
        rows = client.get("/api/personas").json()
        assert any(r["id"] == "pwa-hero" and r["active"] for r in rows)


# --- S7.3 msg_id idempotency ----------------------------------------------
def test_adapter_msg_id_dedup_bounded():
    adapter = WebAdapter()
    adapter.seen_capacity = 3
    assert adapter.is_duplicate("s", "m1") is False
    assert adapter.is_duplicate("s", "m1") is True
    assert adapter.is_duplicate("s", "m2") is False
    # No msg id is never considered duplicate.
    assert adapter.is_duplicate("s", "") is False
    adapter.reset_seen("s")
    assert adapter.is_duplicate("s", "m1") is False
    for i in range(5):
        assert adapter.is_duplicate("t", f"x{i}") is False
    # Capacity evicted the earliest ids.
    assert adapter.is_duplicate("t", "x0") is False
    assert adapter.is_duplicate("t", "x4") is True


def test_reconnect_replay_not_duplicated(tmp_path):
    """A replayed msg_id after reconnect is acked but never submitted twice."""
    app = create_app(Settings(queue_timeout=0.01, data_dir=str(tmp_path)))
    gw = CountingGateway()
    app.state.ec.orchestrator.gateway = gw
    app.state.ec.gateway = gw
    client = TestClient(app)
    with client:
        with client.websocket_connect("/ws/chat?session_id=pwa::web::u1") as ws:
            ws.send_json({"type": "message", "msg_id": "abc123", "text": "你好"})
            first = ws.receive_json()  # delivery receipt
            assert first["type"] == "ack" and first["msg_id"] == "abc123"
            reply = ws.receive_json()  # assistant turn
            assert reply["text"] == "你好呀"
        # Reconnect and replay the same queued message.
        with client.websocket_connect("/ws/chat?session_id=pwa::web::u1") as ws:
            ws.send_json({"type": "message", "msg_id": "abc123", "text": "你好"})
            acked = ws.receive_json()
            assert acked["type"] == "ack" and acked["msg_id"] == "abc123"
        # The duplicate is acked but must never reach the gateway again.
        assert gw.calls == 1


def test_ping_pong():
    app = create_app(Settings())
    with TestClient(app) as client:
        with client.websocket_connect("/ws/chat?session_id=ping::web::u") as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"


# --- S7.4 no third-party platform dependency ------------------------------
def test_no_external_service_urls_in_client():
    """Standalone client talks only to same-origin routes."""
    from pathlib import Path

    static = Path(__file__).resolve().parents[1] / "src" / "static"
    js = (static / "client.js").read_text(encoding="utf-8")
    html = (static / "client.html").read_text(encoding="utf-8")
    for text in (js, html):
        low = text.lower()
        assert "http://" not in low and "https://" not in low
        assert "location.host" in js
