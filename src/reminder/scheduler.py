"""Reminder scheduler (M11/S3.3).

Uses APScheduler (MIT) as the timing engine — `AsyncIOScheduler` runs inside
the app's event loop — and layers two behaviours on top:

  * **Restart recovery**: every pending row in the `reminders` table is
    re-armed on startup, so nothing is lost when the process dies (1.4's
    known defect — its reminders lived in memory only).
  * **Quiet hours**: deliveries scheduled inside the quiet window are
    postponed to its end instead of being dropped or fired at night.

Newly created reminders are picked up by a lightweight rescan job, so
producers only need to write rows into the store.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.reminder.store import ReminderStore

logger = logging.getLogger(__name__)

# Deliver callback: async (session_key, message) -> None
DeliverFn = Callable[[str, str], Awaitable[None]]


def is_quiet(now: datetime, quiet_start: int = 23, quiet_end: int = 8) -> bool:
    """True when `now` falls in [quiet_start, next-day quiet_end)."""
    if quiet_start == quiet_end:
        return False
    if quiet_start < quiet_end:  # window inside a single day, e.g. 13-15
        return quiet_start <= now.hour < quiet_end
    return now.hour >= quiet_start or now.hour < quiet_end


def quiet_end_for(now: datetime, quiet_start: int = 23, quiet_end: int = 8) -> datetime:
    """The next moment the quiet window ends (may be today or tomorrow)."""
    if quiet_end > 23:  # all-day quiet (test/degenerate config): retry in an hour
        return now + timedelta(hours=1)
    target = now.replace(hour=quiet_end, minute=0, second=0, microsecond=0)
    if now.hour >= quiet_end:
        target += timedelta(days=1)
    return target


def next_interval_fire(recurrence: str, now: datetime, last_fire: datetime) -> datetime:
    """Next fire time for recurring rules; returns now + one period."""
    if recurrence == "hourly":
        return now + timedelta(hours=1)
    if recurrence.startswith("interval:"):
        return now + timedelta(seconds=int(recurrence.split(":", 1)[1]))
    if recurrence == "daily":
        return last_fire + timedelta(days=1)
    if recurrence == "weekly":
        return last_fire + timedelta(weeks=1)
    raise ValueError(f"unsupported recurrence: {recurrence}")


class ReminderScheduler:
    def __init__(
        self,
        store: ReminderStore,
        deliver: DeliverFn,
        *,
        quiet_start: int = 23,
        quiet_end: int = 8,
        rescan_seconds: int = 30,
    ) -> None:
        self.store = store
        self.deliver = deliver
        self.quiet_start = quiet_start
        self.quiet_end = quiet_end
        self.rescan_seconds = rescan_seconds
        self._scheduler = AsyncIOScheduler()
        self._scheduled: set[int] = set()

    # --- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        self._scheduler.start()
        self._scheduler.add_job(
            self._rescan, "interval", seconds=self.rescan_seconds, id="rescan"
        )
        self._rescan()  # restart recovery: arm everything pending right away

    async def shutdown(self) -> None:
        self._scheduler.shutdown(wait=False)

    # --- arming ---------------------------------------------------------------
    def _rescan(self) -> None:
        # Overdue rows (including everything pending right after a restart)
        # get a date job in the past, which APScheduler fires immediately.
        for row in self.store.repo.list_reminders(status="pending"):
            self.arm(int(row["id"]))

    def arm(self, reminder_id: int) -> None:
        """(Re)schedule one reminder if it is not armed yet."""
        if reminder_id in self._scheduled:
            return
        rows = [r for r in self.store.repo.list_reminders(status="pending")
                if int(r["id"]) == reminder_id]
        if not rows:
            return
        self._scheduled.add(reminder_id)
        fire_at = datetime.fromtimestamp(rows[0]["fire_at"])
        self._scheduler.add_job(
            self._fire, "date", run_date=fire_at,
            id=f"reminder-{reminder_id}", args=[rows[0]],
        )

    # --- firing -----------------------------------------------------------------
    async def _fire(self, row: dict) -> None:
        rid = int(row["id"])
        self._scheduled.discard(rid)
        now = datetime.now()
        fire_at = datetime.fromtimestamp(row["fire_at"])

        # late or quiet: postpone instead of firing at night
        if is_quiet(now, self.quiet_start, self.quiet_end):
            postponed = quiet_end_for(now, self.quiet_start, self.quiet_end)
            logger.info("reminder %s postponed to %s (quiet hours)", rid, postponed)
            self._rearm(row, postponed)
            return

        try:
            await self.deliver(row["session_key"], row["message"])
        except Exception:
            logger.exception("delivering reminder %s failed", rid)

        if row.get("recurrence", "once") == "once":
            self.store.repo.mark_reminder_fired(rid)
        else:
            self._rearm(row, next_interval_fire(row["recurrence"], now, fire_at))

    def _rearm(self, row: dict, next_fire: datetime) -> None:
        self.store.repo.next_recurrence_fire(int(row["id"]), next_fire.timestamp())
        self.arm(int(row["id"]))
