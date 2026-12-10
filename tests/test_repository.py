"""S2.1 acceptance: session/message persistence survives a repository restart."""

import asyncio
import pytest

from src.config import Settings
from src.core.session import SessionManager
from src.models.message import Segment
from src.storage.repository import SQLiteRepository


def test_session_and_message_round_trip(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    repo.save_session("t1::web::c1", "t1", "u1", "p1", "web", "c1", {"history": [{"role": "user", "content": "hi"}]})
    repo.append_message("t1::web::c1", "user", [{"type": "text", "data": {"text": "hi"}}], tokens=3)

    loaded = repo.load_session("t1::web::c1")
    assert loaded["tenant_id"] == "t1"
    assert loaded["state"]["history"][0]["content"] == "hi"
    msgs = repo.get_messages("t1::web::c1")
    assert len(msgs) == 1 and msgs[0]["segments"][0]["data"]["text"] == "hi"
    repo.close()


def test_restart_recovery_same_file(tmp_path):
    path = tmp_path / "db.sqlite"
    repo1 = SQLiteRepository(path)
    repo1.save_session("s1", "t", "u", "", "web", "c", {"history": [{"role": "user", "content": "before"}]})
    repo1.close()

    repo2 = SQLiteRepository(path)  # simulate restart
    loaded = repo2.load_session("s1")
    assert loaded["state"]["history"][0]["content"] == "before"
    repo2.close()


def test_config_and_audit_round_trip(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    repo.put_config("k", {"a": 1})
    assert repo.get_config("k") == {"a": 1}
    assert repo.get_config("missing", "d") == "d"
    repo.append_audit("u1", "login", "system", "info", {"ip": "127.0.0.1"})
    assert repo.get_config("missing") is None
    repo.close()


@pytest.mark.asyncio
async def test_session_manager_restores_history_on_restart(tmp_path):
    path = tmp_path / "db.sqlite"
    repo1 = SQLiteRepository(path)

    async def handler(key, text, history):
        return [Segment.text("回复")]

    sm1 = SessionManager(handler, settings=Settings(queue_timeout=0.01), repository=repo1)
    await sm1.submit("s1::web::c1", "第一轮")
    await asyncio.sleep(0.15)
    assert len(repo1.get_messages("s1::web::c1")) == 2
    await sm1.close()
    repo1.close()

    # new process: fresh repo + fresh manager on the same DB file
    repo2 = SQLiteRepository(path)
    sm2 = SessionManager(handler, settings=Settings(queue_timeout=0.01), repository=repo2)
    session = sm2.get("s1::web::c1")
    assert session.history[0]["content"] == "第一轮"
    assert session.history[1]["content"] == "回复"
    await sm2.close()
    repo2.close()


def test_session_isolation_in_repository(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    repo.save_session("A", "t", "u", "", "web", "a", {"history": []})
    repo.save_session("B", "t", "u", "", "web", "b", {"history": []})
    repo.append_message("A", "user", [{"type": "text", "data": {"text": "only A"}}])
    assert len(repo.get_messages("A")) == 1
    assert repo.get_messages("B") == []
    repo.close()
