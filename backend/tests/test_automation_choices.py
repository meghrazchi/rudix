"""Place, schedule, and next time as a person chooses them (AU-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.domains.automations.schemas.choices import Place, Schedule
from app.domains.automations.services.times import is_missed, next_time, start_delay

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.mark.parametrize(
    "values",
    [
        {"mode": "documents"},
        {"mode": "all", "document_ids": [str(uuid4())]},
        {"mode": "collections", "collection_ids": [str(uuid4())] * 51},
        {"mode": "all", "organization_id": str(uuid4())},
    ],
)
def test_a_place_holds_only_what_fits_its_mode(values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Place.model_validate(values)


@pytest.mark.parametrize(
    "values",
    [
        {"kind": "weekly"},
        {"kind": "monthly_first"},
        {"kind": "monthly"},
        {"kind": "monthly", "day": 31},
        {"kind": "daily", "time": "24:00"},
        {"kind": "daily", "timezone": "Nowhere"},
        {"kind": "daily", "cron": "* * * * *"},
    ],
)
def test_a_time_must_be_complete(values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Schedule.model_validate(values)


@pytest.mark.parametrize(
    ("values", "cron", "following"),
    [
        ({"kind": "daily"}, "0 8 * * *", "2026-12-29T07:00"),
        ({"kind": "weekdays", "time": "18:30"}, "30 18 * * mon-fri", "2026-12-28T17:30"),
        ({"kind": "weekly", "weekday": "friday"}, "0 8 * * fri", "2027-01-01T07:00"),
        ({"kind": "monthly", "day": 15}, "0 8 15 * *", "2027-01-15T07:00"),
        ({"kind": "monthly_first", "weekday": "monday"}, "0 8 1-7 * mon", "2027-01-04T07:00"),
        ({"kind": "manual"}, None, None),
    ],
)
def test_the_next_time_is_the_local_one(
    values: dict[str, Any], cron: str | None, following: str | None
) -> None:
    schedule = Schedule.model_validate(values | {"timezone": "Europe/Berlin"})
    assert schedule.cron == cron
    found = next_time(schedule, NOW)
    assert (found.strftime("%Y-%m-%dT%H:%M") if found else None) == following


def test_a_change_is_told_as_often_as_was_chosen() -> None:
    schedule = Schedule(kind="on_change", at_most="weekly")
    assert next_time(schedule, NOW) == NOW + 24 * HOUR
    assert next_time(schedule, NOW, last_news_at=NOW) == NOW + timedelta(days=7)
    assert not is_missed(schedule, NOW - timedelta(days=30), NOW)


def test_what_is_too_old_is_not_caught_up() -> None:
    daily = Schedule(kind="daily")
    due = NOW - HOUR
    assert not is_missed(daily, due, due + 11 * HOUR)
    assert is_missed(daily, due, due + 13 * HOUR)
    weekly = Schedule(kind="weekly", weekday="monday")
    assert is_missed(weekly, due, due + 25 * HOUR)
    assert not is_missed(weekly, due, due + 23 * HOUR)


def test_the_start_is_spread_and_always_the_same() -> None:
    first = UUID(int=1)
    assert start_delay(first, 0) == timedelta(0)
    assert start_delay(first, 600) == start_delay(first, 600) <= timedelta(seconds=600)
    assert len({start_delay(UUID(int=number), 600) for number in range(50)}) > 25
