"""Scheduled evaluation runs (R18-11): times, routes, the poll, reports and isolation."""

# ruff: noqa: F811  (the imported client fixture is used by argument name)

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluation_run_api_r18_09 import World, _world
from test_quality_gate_service_account import client  # noqa: F401  (fixture)

from app.application.evaluations import schedule_reports, schedule_runner
from app.domains.evaluations.repositories import schedules as repository
from app.domains.evaluations.services.schedule_times import (
    ScheduleTimeError,
    minimum_gap_minutes,
    next_run_after,
    parse_cron,
)
from app.models.enums import OrganizationRole
from app.models.evaluation import EvaluationRun
from app.models.evaluation_schedule import EvaluationSchedule
from app.models.notification import Notification
from app.models.organization_member import OrganizationMember
from tests.evaluation_pinned_support import _run, _start

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]
BASE = "/api/v1/evaluations/schedules"
FLAG = "app.core.config.settings.feature_enable_evaluation_schedules"


@pytest.mark.parametrize(
    ("cron", "zone", "after", "expected"),
    [
        # 02:30 does not exist in Berlin on 29 March 2026: the next day.
        ("30 2 * * *", "Europe/Berlin", (2026, 3, 28, 12), (2026, 3, 30, 0, 30)),
        ("0 0 29 2 *", "UTC", (2026, 3, 1, 0), (2028, 2, 29, 0, 0)),
        # 1 June 2026 is a Monday; the tick itself is not "after".
        ("0 6 * * mon", "UTC", (2026, 6, 1, 6), (2026, 6, 8, 6, 0)),
    ],
)
async def test_next_run_is_in_utc_and_respects_the_zone(
    cron: str, zone: str, after: tuple[int, ...], expected: tuple[int, ...]
) -> None:
    moment = datetime(*after, tzinfo=UTC)  # type: ignore[misc, arg-type]
    assert next_run_after(cron, zone, moment) == datetime(*expected, tzinfo=UTC)  # type: ignore
    assert next_run_after(cron, zone, moment.replace(tzinfo=None)).tzinfo is UTC


@pytest.mark.parametrize(
    "cron", ["* * * *", "0 0 30 2 *", "1-999999 * * * *", "*/0 * * * *", "a b c d e"]
)
async def test_bad_expressions_and_zones_are_refused(cron: str) -> None:
    with pytest.raises(ScheduleTimeError):
        next_run_after(cron, "UTC", datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ScheduleTimeError):
        next_run_after("0 1 * * *", "Mars/Olympus", datetime(2026, 1, 1, tzinfo=UTC))
    assert minimum_gap_minutes(parse_cron("*/30 * * * *")) == 30
    assert minimum_gap_minutes(parse_cron("0 1 * * *")) == 1440


def _payload(world: World, **extra: Any) -> dict[str, Any]:
    return {"evaluation_set_id": world.set_id, "name": "Nightly", "cron": "0 2 * * *", **extra}


async def test_routes_validate_authorize_and_isolate(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    off = await client.post(BASE, headers=world.owner, json=_payload(world))
    assert off.status_code == 403
    monkeypatch.setattr(FLAG, True)
    for headers, code in ((world.viewer, 403), (world.stranger, 404)):
        response = await client.post(BASE, headers=headers, json=_payload(world))
        assert response.status_code == code
    for bad, code in (
        ({"cron": "*/5 * * * *"}, "interval_too_short"),
        ({"cron": "0 0 30 2 *"}, "invalid_cron"),
        ({"timezone": "Nowhere/City"}, "invalid_timezone"),
        ({"config": {"executor": "agent_task"}}, "executor_not_allowed"),
    ):
        response = await client.post(BASE, headers=world.owner, json=_payload(world, **bad))
        assert response.json()["detail"]["code"] == code, response.text

    created = await client.post(
        BASE, headers=world.owner, json=_payload(world, config={"top_k": 3})
    )
    assert created.status_code == 201, created.text
    one = f"{BASE}/{created.json()['schedule_id']}"
    assert created.json()["next_run_at"] and created.json()["config"]["top_k"] == 3
    assert (await client.get(BASE, headers=world.viewer)).json()["items"]
    assert (await client.get(BASE, headers=world.stranger)).json()["items"] == []
    assert (await client.get(one, headers=world.viewer)).status_code == 200
    assert (await client.get(one, headers=world.stranger)).status_code == 404
    assert (await client.patch(one, headers=world.viewer, json={})).status_code == 403
    stranger = await client.patch(one, headers=world.stranger, json={"enabled": False})
    assert stranger.status_code == 404
    assert (await client.delete(one, headers=world.stranger)).status_code == 404

    renamed = await client.patch(one, headers=world.owner, json={"name": "Weekly"})
    assert renamed.json()["name"] == "Weekly" and renamed.json()["next_run_at"]
    monkeypatch.setattr(FLAG, False)
    assert (await client.patch(one, headers=world.owner, json={"name": "x"})).status_code == 403
    stopped = await client.patch(one, headers=world.owner, json={"enabled": False})
    assert stopped.json()["enabled"] is False and stopped.json()["next_run_at"] is None
    monkeypatch.setattr(FLAG, True)
    monkeypatch.setattr("app.core.config.settings.evaluation_max_schedules_per_org", 1)
    full = await client.post(BASE, headers=world.owner, json=_payload(world))
    assert full.json()["detail"]["code"] == "schedule_limit_reached"
    assert (await client.delete(one, headers=world.owner)).status_code == 204
    assert (await client.get(one, headers=world.owner)).status_code == 404


class _Poll:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @asynccontextmanager
    async def factory(self) -> AsyncIterator[AsyncSession]:
        yield self.session

    async def __call__(self, now: datetime) -> dict[str, int]:
        return await schedule_runner.run_due_schedules(
            run_task=object(), now=now, session_factory=self.factory
        )


async def _scheduled(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> tuple[World, str, _Poll, datetime]:
    world = await _world(session, monkeypatch)
    monkeypatch.setattr(FLAG, True)
    assert (await _start(world.run_id))["status"] == "completed"
    created = await client.post(BASE, headers=world.owner, json=_payload(world))
    assert created.status_code == 201, created.text
    # Noon, so that no poll a minute later meets the next start of the schedule.
    later = (datetime.now(tz=UTC) + timedelta(days=5)).replace(hour=12, minute=0)
    return world, created.json()["schedule_id"], _Poll(session), later


async def _row(session: AsyncSession, schedule_id: str) -> EvaluationSchedule:
    row = await session.get(EvaluationSchedule, UUID(schedule_id))
    assert row is not None
    await session.refresh(row)
    return row


async def test_one_start_per_tick_and_missed_ticks_collapse(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    assert (await poll(datetime.now(tz=UTC)))["due"] == 0
    assert (await poll(later))["errors"] == 0
    await poll(later)
    row = await _row(db_session, schedule_id)
    assert world.enqueued == [str(row.last_run_id)]
    assert row.next_run_at is not None and row.next_run_at.replace(tzinfo=UTC) > later
    run = await _run(db_session, str(row.last_run_id))
    assert run.triggered_by == "schedule" and run.idempotency_key.startswith("schedule:")

    # The first scheduled run is still queued: the next tick starts nothing.
    await poll(later + timedelta(days=1))
    row = await _row(db_session, schedule_id)
    assert row.last_error_code == "previous_run_active" and len(world.enqueued) == 1
    lost = await repository.patch(
        db_session,
        organization_id=world.org_id,
        schedule_id=UUID(schedule_id),
        values={"next_run_at": later},
        expected={"next_run_at": later - timedelta(days=99)},
    )
    assert lost is False


@pytest.mark.parametrize(
    ("break_it", "code", "enabled"),
    [
        ("role", "owner_not_allowed", False),
        ("owner", "owner_not_allowed", False),
        ("feature", "feature_disabled", True),
        ("quota", "quota_exceeded", True),
        ("documents", "access_denied", False),
        ("config", "configuration_invalid", False),
    ],
)
async def test_a_tick_that_may_not_start_records_why(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    break_it: str,
    code: str,
    enabled: bool,
) -> None:
    world, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    row = await _row(db_session, schedule_id)
    if break_it == "role":
        member = (
            await db_session.execute(
                select(OrganizationMember).where(OrganizationMember.user_id == row.owner_id)
            )
        ).scalar_one()
        member.role = OrganizationRole.viewer.value
    elif break_it == "owner":
        row.owner_id = None
    elif break_it == "feature":
        monkeypatch.setattr(FLAG, False)
    elif break_it == "documents":
        row.config = {"selected_document_ids": ["00000000-0000-0000-0000-000000000009"]}
    elif break_it == "config":
        row.config = {"top_k": 0}
    else:

        async def refuse(*args: Any, **kwargs: Any) -> None:
            raise HTTPException(status_code=429, detail="quota")

        monkeypatch.setattr(schedule_runner._plans, "ensure_within_limit", refuse)
    await db_session.commit()
    await poll(later)
    row = await _row(db_session, schedule_id)
    assert world.enqueued == []
    assert (row.last_error_code, row.enabled) == (code, enabled)
    assert (row.disabled_reason is None) is enabled
    assert (row.next_run_at is not None) is enabled


async def test_reports_failure_and_regression_once_without_text(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    regressions: list[str] = []

    async def compare(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"regressions": regressions}

    monkeypatch.setattr(schedule_reports, "compare_runs", compare)

    async def finish(status: str, day: int) -> list[Notification]:
        await poll(later + timedelta(days=day))
        row = await _row(db_session, schedule_id)
        run = await db_session.get(EvaluationRun, row.notify_run_id)
        assert run is not None
        run.status = status
        await db_session.commit()
        await poll(later + timedelta(days=day, minutes=1))
        await poll(later + timedelta(days=day, minutes=2))
        assert (await _row(db_session, schedule_id)).notify_run_id is None
        rows = await db_session.execute(
            select(Notification).where(Notification.organization_id == world.org_id)
        )
        return list(rows.scalars().all())

    assert await finish("completed", 0) == []
    regressions.extend(["faithfulness", "relevance"])
    notes = await finish("completed", 1)
    assert [n.title for n in notes] == ["Scheduled evaluation regressed"]
    assert notes[0].message is not None and notes[0].message.startswith("2 metric(s)")
    notes = await finish("failed", 2)
    assert sorted(n.title for n in notes)[0] == "Scheduled evaluation failed"
    assert len(notes) == 2
