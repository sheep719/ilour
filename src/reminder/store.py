"""Reminder storage and natural-language parsing (M11).

The parser turns phrases like "明天早上8点开会"、"3小时后叫我吃药"、"每天21点
写日记" into a concrete fire time plus an optional recurrence rule. Parsing is
rule-based and deterministic; LLM output (if any upstream project did it that
way) is deliberately NOT used here so that tests can stay offline.

Storage goes through the repository's `reminders` table, so reminders survive
process restarts — the acceptance goal of S3.2.
"""

from __future__ import annotations

import re
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta

from src.storage.repository import Repository

_RECURRENCE_PAT = re.compile(r"(每天|每日|每周|每小时|每\d+\s*(?:分钟|小时|天))")

# absolute point-in-time within a day: optional period + clock
_CLOCK_PAT = re.compile(
    r"(上午|早上|凌晨|中午|下午|晚上|今晚)?\s*(\d{1,2})\s*[点:：]\s*(\d{1,2})?分?"
)
_DAY_OFFSET_PAT = re.compile(r"(今天|明天|后天)")

# relative offsets
_REL_PAT = re.compile(r"(\d+)\s*(分钟|小时|天|周)\s*后")


@dataclass
class ParsedReminder:
    message: str
    fire_at: float  # epoch seconds
    recurrence: str  # "once" | "daily" | "weekly" | "hourly" | "interval:3600"


def parse_when(text: str, *, now: datetime | None = None) -> ParsedReminder | None:
    """Extract (task, fire_at, recurrence) from a reminder request.

    Returns None when no time expression is found (caller may then ask the
    user for clarification instead of guessing).
    """
    base = now or datetime.now()
    cleaned = text.strip()

    # strip the reminder verbs so the task text stays readable
    task = re.sub(
        r"^(请|麻烦|帮忙)?(记得)?(给我)?(设置一个?)?(提醒|闹钟|定时(任务)?)",
        "", cleaned,
    ).strip()
    task = re.sub(r"(叫我|提醒我|通知我|别忘(?:了)?(?:做)?|记得做)", "", task).strip(" ，。,.")
    if not task:
        task = cleaned

    recurrence = "once"
    rec_match = _RECURRENCE_PAT.search(cleaned)
    if rec_match:
        token = rec_match.group(1)
        if token in {"每天", "每日"}:
            recurrence = "daily"
        elif token == "每周":
            recurrence = "weekly"
        elif token == "每小时":
            recurrence = "hourly"
        else:
            amount, unit = re.match(r"每(\d+)\s*(分钟|小时|天)", token).groups()
            seconds = {"分钟": 60, "小时": 3600, "天": 86400}[unit] * int(amount)
            recurrence = f"interval:{seconds}"

    fire_at = _compute_fire_at(cleaned, base)
    if fire_at is None:
        # interval-style recurrences start at now + one interval
        if recurrence == "hourly":
            fire_at = (base + timedelta(hours=1)).timestamp()
        elif recurrence.startswith("interval:"):
            fire_at = (base + timedelta(seconds=int(recurrence.split(":", 1)[1]))).timestamp()
        else:
            return None
    if fire_at <= base.timestamp():
        fire_at = _roll_to_next_day(fire_at, base)
    return ParsedReminder(message=task, fire_at=fire_at, recurrence=recurrence)


def _compute_fire_at(text: str, base: datetime) -> float | None:
    rel = _REL_PAT.search(text)
    if rel:
        amount, unit = rel.groups()
        seconds = {"分钟": 60, "小时": 3600, "天": 86400, "周": 604800}[unit]
        return (base + timedelta(seconds=seconds * int(amount))).timestamp()

    day_shift = 0
    if (m := _DAY_OFFSET_PAT.search(text)):
        day_shift = {"今天": 0, "明天": 1, "后天": 2}[m.group(1)]

    clock = _CLOCK_PAT.search(text)
    if clock:
        period, hour_s, minute_s = clock.groups()
        hour = int(hour_s)
        minute = int(minute_s) if minute_s else 0
        if period:
            hour = _apply_period(period, hour)
        target = (base + timedelta(days=day_shift)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        return target.timestamp()

    if day_shift:
        # "明天叫我起床" without an hour: default 9am the target day
        target = (base + timedelta(days=day_shift)).replace(
            hour=9, minute=0, second=0, microsecond=0
        )
        return target.timestamp()
    return None


def _apply_period(period: str, hour: int) -> int:
    if period in {"上午", "早上", "凌晨"}:
        return hour if hour < 12 else hour - 12
    if period == "中午":
        return 12 if hour == 12 else hour
    # 下午/晚上/今晚: afternoon-evening mapping
    if hour < 12:
        return hour + 12
    return hour


def _roll_to_next_day(fire_at: float, base: datetime) -> float:
    """A daily reminder whose clock already passed today fires tomorrow."""
    return (base + timedelta(days=1)).replace(
        hour=datetime.fromtimestamp(fire_at).hour,
        minute=datetime.fromtimestamp(fire_at).minute,
        second=0, microsecond=0,
    ).timestamp()


class ReminderStore:
    """Thin service over the repository with parsing built in."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def create_from_text(
        self,
        text: str,
        tenant_id: str,
        session_key: str,
        user_id: str = "",
        *,
        now: datetime | None = None,
    ) -> tuple[int, ParsedReminder] | None:
        parsed = parse_when(text, now=now)
        if parsed is None:
            return None
        rid = self.repo.add_reminder(
            tenant_id=tenant_id,
            user_id=user_id,
            session_key=session_key,
            message=parsed.message,
            fire_at=parsed.fire_at,
            recurrence=parsed.recurrence,
        )
        return rid, parsed

    def pending_for_session(self, session_key: str) -> list[dict]:
        return self.repo.list_reminders(session_key=session_key, status="pending")

    def due_reminders(self, now_ts: float | None = None) -> list[dict]:
        return self.repo.list_reminders(status="pending", due_before=now_ts or _time.time())

    def cancel(self, reminder_id: int) -> bool:
        return self.repo.cancel_reminder(reminder_id)

    def advance_recurrence(self, row: dict, now_ts: float | None = None) -> float | None:
        """After firing a recurring reminder, compute and store its next fire."""
        rec = row.get("recurrence", "once")
        if rec == "once":
            return None
        base = datetime.fromtimestamp(now_ts or _time.time())
        if rec == "daily":
            nxt = base.replace(hour=datetime.fromtimestamp(row["fire_at"]).hour,
                               minute=datetime.fromtimestamp(row["fire_at"]).minute,
                               second=0, microsecond=0) + timedelta(days=1)
        elif rec == "weekly":
            nxt = base + timedelta(weeks=1)
        elif rec == "hourly":
            nxt = base + timedelta(hours=1)
        elif rec.startswith("interval:"):
            nxt = base + timedelta(seconds=int(rec.split(":", 1)[1]))
        else:
            return None
        self.repo.next_recurrence_fire(int(row["id"]), nxt.timestamp())
        return nxt.timestamp()
