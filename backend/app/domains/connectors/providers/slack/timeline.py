"""Slack timestamps (``seconds.microseconds``) and UTC days.

Timestamps in this form have a fixed width, so comparing them as text compares them in time.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

_TS = re.compile(r"\d{10}\.\d{6}")


def is_ts(value: object) -> bool:
    return isinstance(value, str) and _TS.fullmatch(value) is not None


def ts_time(ts: str) -> datetime:
    seconds, micros = ts.split(".")
    return datetime.fromtimestamp(int(seconds), UTC) + timedelta(microseconds=int(micros))


def ts_day(ts: str) -> date:
    return ts_time(ts).date()


def ts_of(moment: datetime) -> str:
    return f"{int(moment.timestamp()):010d}.000000"


def day_start(day: date) -> str:
    return ts_of(datetime(day.year, day.month, day.day, tzinfo=UTC))


def next_day(day: date) -> str:
    return day_start(day + timedelta(days=1))


def just_before(ts: str) -> str:
    """The last timestamp before a full second; Slack leaves out messages at a limit itself."""
    return f"{int(ts.split('.')[0]) - 1:010d}.999999"


def history_start(now: datetime, months: int) -> str:
    """Start of the UTC day ``months`` months ago, so a day is never read in part."""
    index = now.year * 12 + now.month - 1 - months
    # Day 28 exists in every month.
    return day_start(date(index // 12, index % 12 + 1, min(now.day, 28)))


def days_from(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]
