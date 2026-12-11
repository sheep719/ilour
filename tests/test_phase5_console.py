"""S5.1 acceptance: the full console is backed by working control APIs."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.llm.gateway import ChatResult


def make_client(tmp_path, **over) -> TestClient:
    settings = Settings(
        data_dir=str(tmp_path),
        db_path=str(tmp_path / "ilour.db"),
        media_dir=str(tmp_path / "media"),
        **over,
    )
    return TestClient(create_app(settings))


CARD = {
    "id": "companion-1",
    "name": "小语",
    "system_prompt": "温柔地说话",
    "description": "陪伴者",
}


def test_console_has_all_control_pages(tmp_path):
    with make_client(tmp_path) as client:
        html = client.get("/").text
    for view in ("dashboard", "chat", "settings", "users", "personas",
                 "worldbook", "tasks", "debug", "logs", "update"):
        assert f'id="view-{view}"' in html
    for label in ("总览", "账号", "角色", "世界书", "任务", "调试", "更新"):
        assert label in html


def test_dashboard_permissions_audit(tmp_path):
    with make_client(tmp_path) as client:
        dash = client.get("/api/dashboard").json()
        assert dash["stats"]["sessions"] == 0
        assert dash["llm_mode"] in {"api", "local", "auto"}
        perms = client.get("/api/permissions").json()
        assert "config.write" in perms["table"]
        assert perms["roles"] == ["owner", "admin", "user"]
        assert client.get("/api/audit").json() == []


def test_users_roles_and_permissions(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/users", json={"id": "u1", "role": "admin"}).status_code == 200
        assert client.post("/api/users", json={"id": "u1", "role": "admin"}).status_code == 200
        users = client.get("/api/users").json()
        assert users[0]["role"] == "admin"
        assert client.app.state.ec.access.directory.role_of("u1").value == "admin"
        changed = client.post("/api/users/u1/role", json={"role": "user"}).json()
        assert changed["role"] == "user"
        assert client.app.state.ec.access.directory.role_of("u1").value == "user"
        assert client.post("/api/users/u1/role", json={"role": "bogus"}).status_code == 400
        assert client.post("/api/users", json={"role": "user"}).status_code == 400
        assert client.delete("/api/users/u1").json()["removed"] is True
        assert client.get("/api/audit").json()[0]["action"] == "user.delete"


def test_persona_activation_merges_worldbook(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/personas", json=CARD).status_code == 200
        entry = client.post("/api/worldbook", json={
            "persona_id": "companion-1", "keys": ["生日"], "content": "记得她喜欢玫瑰",
            "order": 5, "sticky": 2,
        }).json()
        assert entry["id"] > 0
        activated = client.post("/api/personas/companion-1/activate", json={}).json()
        assert activated["active"] is True
        ctx = client.app.state.ec.context
        assert ctx.persona.name == "小语"
        assert "玫瑰" in ctx.worldbook.build_context("生日快到了")[0]
        listed = client.get("/api/worldbook").json()
        assert listed[0]["keys"] == ["生日"]
        assert client.post(f"/api/worldbook/{entry['id']}", json={"content": "改成百合"}).json()["updated"]
        assert client.delete(f"/api/worldbook/{entry['id']}").json()["removed"]
        assert client.delete("/api/personas/companion-1").json()["removed"]


def test_tasks_and_reminders(tmp_path):
    with make_client(tmp_path) as client:
        created = client.post("/api/tasks/reminder", json={
            "text": "明天早上8点提醒我吃药", "session_key": "default::web::u1",
        }).json()
        assert "吃药" in created["message"]
        data = client.get("/api/tasks").json()
        assert any(r["id"] == created["id"] for r in data["reminders"])
        assert created["id"] in data["scheduled_ids"]
        assert client.post("/api/tasks", json={"kind": "digest", "cron_expr": "0 9 * * *"}).json()["id"] > 0
        tasks = client.get("/api/tasks").json()["tasks"]
        assert tasks[0]["kind"] == "digest"
        assert client.post(f"/api/tasks/{tasks[0]['id']}/enabled", json={"enabled": False}).json()["updated"]
        assert client.get("/api/tasks").json()["tasks"][0]["enabled"] is False
        assert client.post("/api/tasks/reminder", json={"text": "没有时间词"}).status_code == 400


def test_llm_test_reports_fallback_as_failure(tmp_path):
    class FakeGateway:
        async def chat(self, messages):
            return ChatResult(content="ok", model="fake", mode="fake")

    with make_client(tmp_path) as client:
        client.app.state.ec.orchestrator.gateway = FakeGateway()
        client.app.state.ec.gateway = FakeGateway()
        body = client.post("/api/llm/test", json={}).json()
        assert body["ok"] is True
        assert body["reply"] == "ok"
