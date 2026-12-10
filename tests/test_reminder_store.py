"""Tests for reminder persistence and parsing (S3.2)."""

from __future__ import annotations

import time as _time
from datetime import datetime

import pytest

from src.reminder.store import ReminderStore, parse_when
from src.storage.repository import SQLiteRepository


@pytest.fixture()
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "test.db"))
    yield r
    r.close()


# --- parsing ----------------------------------------------------------------
def test_parse_relative_minutes():
    base = datetime(2026, 12, 10, 15, 0, 0)
    parsed = parse_when("30分钟后提醒我吃药", now=base)
    assert parsed is not None
    assert parsed.recurrence == "once"
    assert parsed.fire_at == datetime(2026, 12, 10, 15, 30).timestamp()
    assert "吃药" in parsed.message


def test_parse_tomorrow_morning():
    base = datetime(2026, 12, 10, 15, 0, 0)
    parsed = parse_when("明天早上8点叫我起床", now=base)
    assert parsed is not None
    expect = datetime(2026, 12, 11, 8, 0).timestamp()
    assert parsed.fire_at == expect


def test_parse_this_evening():
    base = datetime(2026, 12, 10, 10, 0, 0)
    parsed = parse_when("今晚9点提醒我浇花", now=base)
    assert parsed.fire_at == datetime(2026, 12, 10, 21, 0).timestamp()


def test_parse_daily_recurrence_rolls_to_tomorrow_when_passed():
    base = datetime(2026, 12, 10, 15, 0, 0)
    parsed = parse_when("每天早上7点提醒我背单词", now=base)
    assert parsed.recurrence == "daily"
    assert parsed.fire_at == datetime(2026, 12, 11, 7, 0).timestamp()


def test_parse_interval_recurrence():
    base = datetime(2026, 12, 10, 15, 0, 0)
    parsed = parse_when("每2小时提醒我喝水", now=base)
    assert parsed.recurrence == "interval:7200"


def test_parse_no_time_returns_none():
    assert parse_when("记得提醒我") is None


# --- persistence -------------------------------------------------------------
def test_create_and_query_pending():
    store = ReminderStore(repo := _repo())
    rid = store.create_from_text("明天早上8点叫我起床", "t1", "t1::web::c1", "u1")
    assert rid is not None
    pending = store.pending_for_session("t1::web::c1")
    assert len(pending) == 1
    assert pending[0]["id"] == rid[0]


def _repo(tmp=None):
    import tempfile, pathlib
    d = pathlib.Path(tempfile.mkdtemp())
    return SQLiteRepository(str(d / "r.db"))


def test_due_filtering():
    store = ReminderStore(_repo())
    rid, parsed = store.create_from_text("10分钟后提醒我喝水", "t", "s", "u")
    row = store.due_reminders(now_ts=parsed.fire_at + 1)
    assert len(row) == 1
    assert store.due_reminders(now_ts=parsed.fire_at - 100) == []


def test_cancel_marks_canceled():
    store = ReminderStore(_repo())
    rid, _ = store.create_from_text("明天9点提醒我开会", "t", "s", "u")
    assert store.cancel(rid) is True
    assert store.pending_for_session("s") == []
    # second cancel fails: already canceled
    assert store.cancel(rid) is False


def test_reminders_survive_restart():
    """Acceptance goal of S3.2: reminders exist after a fresh process/repo."""
    d = None
    import tempfile, pathlib
    d = pathlib.Path(tempfile.mkdtemp())
    repo1 = SQLiteRepository(str(d / "restart.db"))
    store1 = ReminderStore(repo1)
    _, parsed = store1.create_from_text("每天21点写日记", "t", "s1", "u")
    repo1.close()

    repo2 = SQLiteRepository(str(d / "restart.db"))
    store2 = ReminderStore(repo2)
    rows = store2.pending_for_session("s1")
    repo2.close()
    assert len(rows) == 1
    assert rows[0]["fire_at"] == parsed.fire_at
    assert rows[0]["recurrence"] == "daily"


def test_recurring_advance_re_arms():
    store = ReminderStore(_repo())
    rid, parsed = store.create_from_text("每天早上8点叫我起床", "t", "s", "u")
    rows = store.pending_for_session("s")
    store.repo.mark_reminder_fired(int(rows[0]["id"]))
    nxt = store.advance_recurrence(rows[0], now_ts=parsed.fire_at)
    assert nxt is not None
    again = store.pending_for_session("s")
    assert len(again) == 1
    assert again[0]["fire_at"] == parsed.fire_at + 86400
    assert again[0]["status"] == "pending"
