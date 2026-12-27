"""Automation tables, settings, flag, and retention (AU-02)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations import retention
from app.core.config import settings
from app.core.settings.automations import validate_automation_lease
from app.core.settings.workers import WorkersSettings
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.quota.services.quota_service import SYSTEM_DEFAULT_LIMITS
from app.models.automation import Automation, AutomationRun
from app.models.automation_result import AutomationResult
from app.workers.pools import default_pool_queues
from app.workers.queues import task_queue_names
from tests.automation_support import (
    NOW,
    add_automation,
    add_result,
    add_run,
    make_world,
    same_session,
)

pytestmark = pytest.mark.both_dialects


async def _count(session: AsyncSession, model: Any) -> int:
    return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "values",
    [
        {"status": "paused", "next_run_at": None},  # no reason
        {"pause_reason": "failing"},  # a reason while active
        {"status": "draft"},  # due while not active
        {"status": "gone", "next_run_at": None},
        {"trigger_type": "webhook"},
    ],
)
async def test_impossible_states_are_refused(
    db_session: AsyncSession, values: dict[str, Any]
) -> None:
    world = await make_world(db_session)
    with pytest.raises(IntegrityError):
        await add_automation(world, **values)
    await db_session.rollback()


@pytest.mark.asyncio
async def test_one_tick_makes_one_run(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    automation = await add_automation(world)
    await add_run(world, automation, tick_key="2026-12-28T08:00")
    with pytest.raises(IntegrityError):
        await add_run(world, automation, tick_key="2026-12-28T08:00")
    await db_session.rollback()


@pytest.mark.asyncio
async def test_retention_keeps_the_newest_result(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(retention, "_BATCH", 1)
    world = await make_world(db_session)
    active = await add_automation(world)
    old = NOW - timedelta(days=200)
    past = {"expires_at": NOW - timedelta(days=1)}
    first = await add_result(world, active, created_at=old, **past)
    newest = await add_result(world, active, created_at=old + timedelta(days=1), **past)
    preview = await add_result(
        world, active, kind="preview", created_at=NOW - timedelta(days=2), **past
    )
    await add_run(world, active, status="failed", created_at=old)
    live = await add_run(world, active, status="running", created_at=old)
    young = await add_run(world, active, status="finished", created_at=NOW)
    await add_automation(
        world, status="draft", next_run_at=None, created_at=NOW - timedelta(hours=25)
    )
    kept_draft = await add_automation(world, status="draft", next_run_at=None, created_at=NOW)
    gone = {"status": "paused", "next_run_at": None, "pause_reason": "owner_left"}
    await add_automation(world, paused_at=NOW - timedelta(days=91), **gone)
    waiting = await add_automation(world, paused_at=NOW - timedelta(days=89), **gone)

    counts = await retention.purge(now=NOW, session_factory=same_session(db_session))
    assert counts == {"results": 2, "drafts": 1, "orphans": 1, "runs": 1}
    results = set((await db_session.execute(select(AutomationResult.id))).scalars())
    assert results == {newest.id} and first.id not in results and preview.id not in results
    runs = set((await db_session.execute(select(AutomationRun.id))).scalars())
    # The runs of the two deleted results are new and stay until their own time.
    assert {live.id, young.id, newest.run_id} <= runs and len(runs) == 5
    automations = set((await db_session.execute(select(Automation.id))).scalars())
    assert automations == {active.id, kept_draft.id, waiting.id}


@pytest.mark.asyncio
async def test_the_flag_is_off_by_default(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    flags = FeatureFlagService()
    key = {"organization_id": world.organization_id, "flag_name": "automations"}
    assert await flags.is_enabled(db_session, **key) is False
    monkeypatch.setattr(settings, "feature_enable_automations", True)
    assert await flags.is_enabled(db_session, **key) is True


def test_settings_limits_and_queue() -> None:
    assert SYSTEM_DEFAULT_LIMITS["automation_runs"]["hard_limit"] is None
    assert "default" in task_queue_names(settings)
    assert settings.celery_queue_automations in default_pool_queues(settings)["default"]
    with pytest.raises(ValidationError, match="CELERY_QUEUE_AUTOMATIONS"):
        WorkersSettings(celery_queue_automations="bad queue!")
    validate_automation_lease(settings)
    short = settings.model_copy(update={"automation_lease_seconds": 240})
    with pytest.raises(ValueError, match="automation_lease_seconds"):
        validate_automation_lease(short)
