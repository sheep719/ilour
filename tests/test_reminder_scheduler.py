"""Tests for the reminder scheduler (S3.3)."""

from __future__ import annotations

import time as _time
from datetime import datetime, timedelta

import pytest

from src.reminder.scheduler import (
    ReminderScheduler,
    is_quiet,
    next_interval_fire,
    quiet_end_for,
)
from src.reminder.store import ReminderStore
from src.storage.repository import SQLiteRepository


@pytest.fixture()
def store(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "sched.db"))
    yield ReminderStore(repo)
    repo.close()


# --- quiet hours --------------------------------------------------------------
def test_is_quiet_windows():
    assert is_quiet(datetime(2026, 12, 10, 23, 30)) is True
    assert is_quiet(datetime(2026, 12, 10, 3, 0)) is True
    assert is_quiet(datetime(2026, 12, 10, 12, 0)) is False
    assert is_quiet(datetime(2026, 12, 10, 7, 59)) is True
    assert is_quiet(datetime(2026, 12, 10, 8, 0)) is False
    # degenerate config: no quiet window
    assert is_quiet(datetime(2026, 12, 10, 23, 0), 23, 23) is False


def test_quiet_end_computation():
    assert quiet_end_for(datetime(2026, 12, 10, 23, 30)) == datetime(2026, 12, 11, 8, 0)
    assert quiet_end_for(datetime(2026, 12, 10, 3, 0)) == datetime(2026, 12, 10, 8, 0)
    assert quiet_end_for(datetime(2026, 12, 10, 12, 0)) == datetime(2026, 12, 11, 8, 0)


def test_next_interval_fire_variants():
    now = datetime(2026, 12, 10, 12, 0)
    last = datetime(2026, 12, 10, 8, 0)
    assert next_interval_fire("hourly", now, last) == now + timedelta(hours=1)
    assert next_interval_fire("interval:600", now, last) == now + timedelta(seconds=600)
    assert next_interval_fire("daily", now, last) == last + timedelta(days=1)
    assert next_interval_fire("weekly", now, last) == last + timedelta(weeks=1)
    with pytest.raises(ValueError):
        next_interval_fire("monthly", now, last)


# --- firing path (direct, no wall-clock waiting) --------------------------------
class DeliverySpy:
    def __init__(self) -> None:
        self.delivered: list[tuple[str, str]] = []

    async def __call__(self, session_key: str, message: str) -> None:
        self.delivered.append((session_key, message))


@pytest.mark.asyncio
async def test_fire_once_delivers_and_marks_fired(store):
    spy = DeliverySpy()
    sched = ReminderScheduler(store, spy, rescan_seconds=3600)
    rid, parsed = store.create_from_text("2分钟后提醒我喝水", "t", "s1", "u")
    row = store.pending_for_session("s1")[0]
    await sched._fire(row)
    assert spy.delivered == [("s1", parsed.message)]
    assert store.pending_for_session("s1") == []
    rows = store.repo.list_reminders(session_key="s1", status="fired")
    assert len(rows) == 1 and rows[0]["id"] == rid


@pytest.mark.asyncio
async def test_fire_recurring_re_arms(store):
    spy = DeliverySpy()
    sched = ReminderScheduler(store, spy, rescan_seconds=3600)
    _, parsed = store.create_from_text("每1小时提醒我喝水", "t", "s1", "u")
    row = store.pending_for_session("s1")[0]
    await sched._fire(row)
    assert len(spy.delivered) == 1
    again = store.pending_for_session("s1")
    assert len(again) == 1
    assert again[0]["fire_at"] > row["fire_at"]


@pytest.mark.asyncio
async def test_quiet_hours_postpone_delivery(store):
    spy = DeliverySpy()
    sched = ReminderScheduler(store, spy, quiet_start=0, quiet_end=24)  # always quiet
    _, parsed = store.create_from_text("10分钟后提醒我喝水", "t", "s1", "u")
    row = store.pending_for_session("s1")[0]
    await sched._fire(row)
    assert spy.delivered == []  # never delivered inside quiet hours
    again = store.pending_for_session("s1")
    assert len(again) == 1  # postponed, still pending, later fire time
    assert again[0]["fire_at"] > row["fire_at"]


@pytest.mark.asyncio
async def test_restart_recovery_arms_pending(store):
    """Acceptance goal of S3.3: pending reminders are re-armed after restart."""
    store.create_from_text("1小时后提醒我开会", "t", "s1", "u")
    spy = DeliverySpy()
    sched = ReminderScheduler(store, spy, rescan_seconds=3600)
    sched.start()
    try:
        # armed job exists for the pending row
        jobs = sched._scheduler.get_jobs()
        assert any(j.id.startswith("reminder-") for j in jobs)
    finally:
        await sched.shutdown()
