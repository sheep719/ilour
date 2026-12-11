"""S6.4 acceptance: data export/erase, retention and log redaction."""

import time

import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.routes import RingHandler
from src.config import Settings
from src.security.privacy import PrivacyService


def make_settings(tmp_path) -> Settings:
    data = tmp_path / "data"
    return Settings(
        data_dir=str(data), db_path=str(data / "ilour.db"),
        media_dir=str(tmp_path / "media"), privacy_days=30,
    )


def seed(repo):
    repo.save_session("s::web::u1", "default", "u1", "", "web", "c1", {})
    repo.append_message("s::web::u1", "user", [{"type": "text", "data": {"text": "你好"}}])
    repo.append_episode("r1", "s::web::u1", "user", "内容", tenant_id="default", user_id="u1")
    repo.add_fact("喜欢猫", tenant_id="default", user_id="u1")
    repo.add_reminder("default", "u1", "s::web::u1", "吃药", time.time() + 3600)
    repo.save_session("s::web::u2", "default", "u2", "", "web", "c2", {})


def test_export_contains_only_target_user_data(tmp_path):
    app = create_app(make_settings(tmp_path))
    repo = app.state.ec.repo
    seed(repo)
    svc = PrivacyService(repo)
    data = svc.export("u1", "default")
    assert len(data["sessions"]) == 1
    assert len(data["messages"]) == 1
    assert len(data["episodes"]) == 1
    assert len(data["memory_facts"]) == 1
    assert len(data["reminders"]) == 1
    assert "secrets" not in data and "personas" not in data


def test_erase_removes_all_user_rows_but_keeps_others(tmp_path):
    app = create_app(make_settings(tmp_path))
    repo = app.state.ec.repo
    seed(repo)
    svc = PrivacyService(repo)
    counts = svc.erase("u1", "default")
    assert counts["sessions"] == 1
    assert repo.export_user_data("u1", "default")["sessions"] == []
    assert repo.export_user_data("u2", "default")["sessions"].__len__() == 1


def test_retention_purges_old_rows_only(tmp_path):
    app = create_app(make_settings(tmp_path))
    repo = app.state.ec.repo
    svc = PrivacyService(repo, privacy_days=30)
    now = time.time()
    repo.save_session("old::web::u", "default", "u", "", "web", "c", {})
    with repo._cursor() as cur:
        cur.execute("UPDATE sessions SET updated_at = ? WHERE key = ?", (now - 40 * 86400, "old::web::u"))
    repo.save_session("new::web::u", "default", "u", "", "web", "c", {})
    result = svc.enforce_retention(now=now)
    assert result["rows"]["sessions"] == 1
    assert repo.load_session("new::web::u") is not None


def test_log_ring_redacts_credentials():
    import logging

    from src.api.routes import _log_ring

    _log_ring.clear()
    handler = RingHandler(level=logging.INFO)
    handler.emit(logging.LogRecord("t", logging.INFO, "f", 1, "key sk-abcdef123456 used", (), None))
    assert "sk-abcdef123456" not in _log_ring[-1]
    assert "[redacted]" in _log_ring[-1]


def test_privacy_api(tmp_path):
    app = create_app(make_settings(tmp_path))
    repo = app.state.ec.repo
    seed(repo)
    with TestClient(app) as client:
        exported = client.get("/api/privacy/export", params={"user_id": "u1"}).json()
        assert len(exported["sessions"]) == 1
        deleted = client.post("/api/privacy/delete", json={"user_id": "u1"}).json()
        assert deleted["deleted"]["sessions"] == 1
        assert client.get("/api/privacy/export", params={"user_id": "u1"}).json()["sessions"] == []
        retention = client.post("/api/privacy/retention").json()
        assert "cutoff" in retention
