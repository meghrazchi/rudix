"""Shared time rules (AU-00): the skipped and the repeated hour, and the old import path."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.domains.evaluations.services import schedule_times
from app.shared import scheduling
from app.shared.scheduling import cron as cron_module
from app.shared.scheduling import next_run_after

BERLIN = "Europe/Berlin"


@pytest.mark.parametrize(
    ("cron", "zone", "after", "skip", "late"),
    [
        # The clock jumps from 02:00 to 03:00 on 29 March 2026: 03:00 is 01:00 UTC.
        (
            "30 2 * * *",
            BERLIN,
            datetime(2026, 3, 28, 12, tzinfo=UTC),
            datetime(2026, 3, 30, 0, 30, tzinfo=UTC),
            datetime(2026, 3, 29, 1, 0, tzinfo=UTC),
        ),
        (
            "0 2 * * *",
            BERLIN,
            datetime(2026, 3, 28, 12, tzinfo=UTC),
            datetime(2026, 3, 30, 0, 0, tzinfo=UTC),
            datetime(2026, 3, 29, 1, 0, tzinfo=UTC),
        ),
        # Half an hour is skipped on Lord Howe Island: 02:15 becomes 02:30 (+11:00).
        (
            "15 2 * * *",
            "Australia/Lord_Howe",
            datetime(2026, 10, 3, 0, tzinfo=UTC),
            datetime(2026, 10, 4, 15, 15, tzinfo=UTC),
            datetime(2026, 10, 3, 15, 30, tzinfo=UTC),
        ),
        # An ordinary day is the same for both rules.
        (
            "0 8 * * 1",
            BERLIN,
            datetime(2026, 12, 27, 12, tzinfo=UTC),
            datetime(2026, 12, 28, 7, 0, tzinfo=UTC),
            datetime(2026, 12, 28, 7, 0, tzinfo=UTC),
        ),
    ],
)
def test_skipped_hour(
    cron: str, zone: str, after: datetime, skip: datetime, late: datetime
) -> None:
    assert next_run_after(cron, zone, after) == skip
    assert next_run_after(cron, zone, after, gap="after") == late
    # The late tick is not returned twice.
    assert next_run_after(cron, zone, late, gap="after") > late


def test_repeated_hour_fires_once_at_its_first_occurrence() -> None:
    first = next_run_after(
        "30 2 * * *", BERLIN, datetime(2026, 10, 24, 12, tzinfo=UTC), gap="after"
    )
    assert first == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert next_run_after("30 2 * * *", BERLIN, first, gap="after") == datetime(
        2026, 10, 26, 1, 30, tzinfo=UTC
    )


def test_first_monday_and_the_old_import_path() -> None:
    assert next_run_after("0 8 1-7 * 1", "UTC", datetime(2027, 1, 5, tzinfo=UTC)) == datetime(
        2027, 2, 1, 8, tzinfo=UTC
    )
    for name in schedule_times.__all__:
        assert getattr(schedule_times, name) is getattr(scheduling, name)


def test_a_time_beyond_the_horizon_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cron_module, "_HORIZON_DAYS", 5)
    with pytest.raises(scheduling.ScheduleTimeError, match="never fires"):
        next_run_after("0 8 29 2 *", BERLIN, datetime(2026, 1, 1, tzinfo=UTC))
