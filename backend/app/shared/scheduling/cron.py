"""When a schedule fires: five cron fields in an IANA time zone, stored as UTC.

Shared by evaluation schedules (R18-11) and automations (AU-00). The fields are parsed by
Celery's ``crontab``. Unlike classic cron, a restricted day of month and a restricted day of
week must BOTH match (``0 8 1-7 * 1`` is the first Monday). A repeated wall time fires once.
A wall time skipped by a daylight saving jump is skipped with ``gap="skip"`` (the default) or
fires at the first valid minute after the jump with ``gap="after"``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from typing import Literal
from zoneinfo import ZoneInfo

from celery.schedules import crontab  # type: ignore[import-untyped]

GapRule = Literal["skip", "after"]

_FIELD = re.compile(r"^(?!.*[0-9]{3})[0-9A-Za-z*,/-]{1,40}$")
# Eight years of days reaches the next 29 February from any date.
_HORIZON_DAYS = 366 * 8
# Weekdays and dates repeat together every 28 years between 1901 and 2099.
_CYCLE_START = date(2001, 1, 1)
_CYCLE_DAYS = 28 * 365 + 7


class ScheduleTimeError(ValueError):
    """The expression or the time zone cannot be used; ``code`` is safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CronSpec:
    minutes_of_day: tuple[int, ...]
    days_of_week: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]


def parse_cron(expression: str) -> CronSpec:
    fields = expression.split()
    if len(fields) != 5 or not all(_FIELD.match(field) for field in fields):
        raise ScheduleTimeError("invalid_cron", "Use five cron fields")
    minute, hour, day_of_month, month_of_year, day_of_week = fields
    try:
        parsed = crontab(
            minute=minute,
            hour=hour,
            day_of_week=day_of_week,
            day_of_month=day_of_month,
            month_of_year=month_of_year,
        )
    except Exception as exc:  # the parser raises several unrelated types
        raise ScheduleTimeError("invalid_cron", "The cron expression is not valid") from exc
    minutes = tuple(sorted(h * 60 + m for h in parsed.hour for m in parsed.minute))
    return CronSpec(
        minutes_of_day=minutes,
        days_of_week=frozenset(parsed.day_of_week),
        days_of_month=frozenset(parsed.day_of_month),
        months=frozenset(parsed.month_of_year),
    )


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception as exc:
        raise ScheduleTimeError("invalid_timezone", "Unknown time zone") from exc


def minimum_gap_minutes(spec: CronSpec) -> int:
    """The smallest spacing of two consecutive ticks, in wall clock minutes."""
    times = spec.minutes_of_day
    gaps = [later - earlier for earlier, later in pairwise(times)]
    days = _closest_matching_days(spec)
    if days is not None:
        gaps.append(days * 24 * 60 + times[0] - times[-1])
    # Fewer than two ticks: the expression never fires, which ``next_run_after`` refuses.
    return min(gaps, default=_HORIZON_DAYS * 24 * 60)


def _matches(spec: CronSpec, day: date) -> bool:
    return (
        day.month in spec.months
        and day.day in spec.days_of_month
        and day.isoweekday() % 7 in spec.days_of_week
    )


def _closest_matching_days(spec: CronSpec) -> int | None:
    """The fewest days between two matching days, over a whole Gregorian weekday cycle."""
    closest: int | None = None
    previous: date | None = None
    for offset in range(_CYCLE_DAYS):
        day = _CYCLE_START + timedelta(days=offset)
        if not _matches(spec, day):
            continue
        if previous is not None:
            between = (day - previous).days
            closest = between if closest is None else min(closest, between)
            if closest == 1:
                break
        previous = day
    return closest


def _instant(wall: datetime, tz: ZoneInfo, gap: GapRule) -> datetime | None:
    """The UTC instant of a wall time; ``None`` when the clock jumps over it and ``gap`` skips."""
    instant = wall.replace(tzinfo=tz).astimezone(UTC)
    if instant.astimezone(tz).replace(tzinfo=None) == wall:
        return instant
    if gap == "skip":
        return None
    # The offset before the jump (fold 0) lands after it by as much as ``wall`` is past the
    # jump: walk back to the first minute that exists.
    while (instant - timedelta(minutes=1)).astimezone(tz).replace(tzinfo=None) > wall:
        instant -= timedelta(minutes=1)
    return instant


def next_run_after(
    expression: str, timezone: str, after: datetime, *, gap: GapRule = "skip"
) -> datetime:
    """The first tick strictly after ``after`` (aware, or naive meaning UTC), in UTC."""
    spec, tz = parse_cron(expression), zone(timezone)
    moment = after if after.tzinfo else after.replace(tzinfo=UTC)
    first_day = moment.astimezone(tz).date()
    for offset in range(_HORIZON_DAYS):
        day = first_day + timedelta(days=offset)
        if not _matches(spec, day):
            continue
        for minute_of_day in spec.minutes_of_day:
            wall = datetime.combine(day, time(minute_of_day // 60, minute_of_day % 60))
            instant = _instant(wall, tz, gap)
            if instant is not None and instant > moment:
                return instant
    raise ScheduleTimeError("invalid_cron", "The cron expression never fires")
