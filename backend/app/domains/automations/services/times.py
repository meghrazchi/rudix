"""When an automation is due next (docs/roadmap/AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md, T2)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.domains.automations.schemas.choices import GAP_MINUTES, Schedule
from app.models.automation import AutomationTrigger
from app.shared.scheduling import next_run_after

# Event automations are also looked at without an event, in case one was lost.
SAFETY_CHECK = timedelta(hours=24)


def aware(value: datetime) -> datetime:
    """SQLite returns times without a zone; they are UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def news_gap(schedule: Schedule) -> timedelta:
    """The least time between two results with news of an event automation."""
    return timedelta(minutes=GAP_MINUTES[schedule.at_most])


def next_time(
    schedule: Schedule, after: datetime, *, last_news_at: datetime | None = None
) -> datetime | None:
    """The next planned time, or the next safety check; ``None`` for manual automations."""
    if schedule.trigger is AutomationTrigger.manual:
        return None
    if schedule.trigger is AutomationTrigger.event:
        check = after + SAFETY_CHECK
        if last_news_at is not None:
            check = max(check, aware(last_news_at) + news_gap(schedule))
        return check
    assert schedule.cron is not None
    return next_run_after(schedule.cron, schedule.timezone, after, gap="after")


def is_missed(schedule: Schedule, due: datetime, now: datetime) -> bool:
    """After downtime: older than half the interval, or a day, is not worth catching up."""
    if schedule.trigger is not AutomationTrigger.schedule:
        return False
    following = next_time(schedule, due)
    assert following is not None
    return now - due > min((following - due) / 2, timedelta(hours=24))


def start_delay(automation_id: UUID, spread_seconds: int) -> timedelta:
    """Always the same for one automation, so it starts at the same minute every week."""
    if spread_seconds <= 0:
        return timedelta(0)
    digest = hashlib.sha256(automation_id.bytes).digest()
    return timedelta(seconds=int.from_bytes(digest[:4], "big") % (spread_seconds + 1))
