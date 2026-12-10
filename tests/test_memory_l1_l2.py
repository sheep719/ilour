"""S2.4 acceptance: L1 working window + L2 episode queries by round/time."""

import asyncio
import time

import pytest

from src.config import Settings
from src.core.session import SessionManager
from src.memory.l1_l2 import EpisodicLog, WorkingMemory
from src.models.message import Segment
from src.storage.repository import SQLiteRepository


def test_working_memory_bounded_window():
    wm = WorkingMemory(capacity=3)
    for i in range(5):
        wm.push("s1", "user", f"msg{i}")
    assert [m["content"] for m in wm.get("s1")] == ["msg2", "msg3", "msg4"]
    assert wm.get("other") == []
    wm.clear("s1")
    assert wm.get("s1") == []


def test_episode_record_by_round(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    log = EpisodicLog(repo)
    rid = log.record_turn("s1", "你好", "在呢", tenant_id="t1", user_id="u1", persona_id="p1")
    rows = log.by_round(rid)
    assert len(rows) == 2
    assert rows[0]["content"] == "你好" and rows[0]["role"] == "user"
    assert rows[1]["content"] == "在呢" and rows[1]["role"] == "assistant"
    assert all(r["round_id"] == rid for r in rows)
    repo.close()


def test_episode_by_time_window(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    log = EpisodicLog(repo)
    t0 = time.time()
    log.record("s1", "user", "old", metadata={"tag": "a"})
    time.sleep(0.05)
    t1 = time.time()
    log.record("s1", "user", "new", metadata={"tag": "b"})
    old_only = log.by_time(t0, t1, session_key="s1")
    assert [r["content"] for r in old_only] == ["old"]
    all_rows = log.by_time(t0, session_key="s1")
    assert [r["content"] for r in all_rows] == ["old", "new"]
    repo.close()


def test_episode_scope_isolation(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    log = EpisodicLog(repo)
    log.record("s1", "user", "alice-p1", tenant_id="t1", user_id="alice", persona_id="p1")
    log.record("s2", "user", "alice-p2", tenant_id="t1", user_id="alice", persona_id="p2")
    log.record("s3", "user", "bob-p1", tenant_id="t1", user_id="bob", persona_id="p1")
    assert [r["content"] for r in log.by_scope("t1", "alice", "p1")] == ["alice-p1"]
    assert len(log.by_scope("t1", "alice")) == 2
    assert len(log.by_scope("t2", "alice")) == 0
    repo.close()


@pytest.mark.asyncio
async def test_session_writes_l1_and_l2(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")

    async def handler(key, text, history):
        return [Segment.text("收到:" + text)]

    sm = SessionManager(handler, settings=Settings(queue_timeout=0.01), repository=repo)
    await sm.submit("t1::web::u1", "第一句")
    await asyncio.sleep(0.15)
    assert len(sm.working_memory.get("t1::web::u1")) == 2
    assert len(sm.episodic_log.recent("t1::web::u1")) == 2
    await sm.close()
    repo.close()
