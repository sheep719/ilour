"""S1.9 Phase 1 acceptance: multi-turn chat, segmented sending, no plaintext key.

Uses a fake gateway and a temporary data dir so no real key/network is involved.
"""

import json
import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.llm.gateway import ChatResult


class ScriptedGateway:
    """Returns scripted replies in order, recording the messages it receives."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []
        self.last_usage = {"mode": "fake", "total_tokens": 11}

    async def chat(self, messages):
        self.seen.append(list(messages))
        return ChatResult(content=self.replies.pop(0), model="fake", mode="fake")


def make_app(replies, data_dir, **settings_kwargs):
    settings = Settings(queue_timeout=0.02, data_dir=str(data_dir), **settings_kwargs)
    app = create_app(settings)
    gw = ScriptedGateway(replies)
    app.state.ec.orchestrator.gateway = gw
    app.state.ec.gateway = gw
    return app, gw


@pytest.mark.asyncio
async def test_e2e_multi_turn_and_segmented(tmp_path):
    # First reply has two segments separated by '$'.
    app, gw = make_app(
        ["第一轮A$第一轮B", "第二轮回复"],
        tmp_path,
    )
    with TestClient(app) as client:
        with client.websocket_connect("/ws/chat?session_id=e2e::web::u1") as ws:
            ws.send_json({"text": "你好"})
            first = ws.receive_json()
            assert [s["data"]["text"] for s in first["segments"]] == ["第一轮A", "第一轮B"]

            ws.send_json({"text": "再说点"})
            second = ws.receive_json()
            assert second["text"] == "第二轮回复"

    # Second turn's prompt must include first-turn history (multi-turn continuity).
    assert len(gw.seen) == 2
    second_prompt = gw.seen[1]
    assert any(m["content"] == "你好" for m in second_prompt)
    assert any(m["content"] == "第一轮A第一轮B" for m in second_prompt)


def test_e2e_secret_not_plaintext_on_disk(tmp_path):
    app, _ = make_app([], tmp_path, llm_api_key="sk-do-not-leak")
    settings = app.state.ec.settings
    settings.save_overlay({"llm_temperature": 0.5, "llm_api_key": "sk-injected-plaintext"})
    overlay_file = tmp_path / "config.json"
    assert overlay_file.exists()
    raw = overlay_file.read_text(encoding="utf-8")
    assert "sk-do-not-leak" not in raw
    assert "sk-injected-plaintext" not in raw
    parsed = json.loads(raw)
    assert "llm_api_key" not in parsed
    assert parsed["llm_temperature"] == 0.5
    # public API also masks the key
    with TestClient(app) as client:
        body = client.get("/api/settings").text
        assert "sk-do-not-leak" not in body


def test_e2e_stop_interrupts_and_no_stale_output(tmp_path):
    app, _ = make_app(["不应该出现"], tmp_path)
    with TestClient(app) as client:
        resp = client.post("/api/chat/stop", json={"session_key": "stop::web::u1"})
        assert resp.json()["stopped"] is True
        # after stop, pending queue is empty
        session = app.state.ec.sessions.get("stop::web::u1")
        assert session.pending == []
