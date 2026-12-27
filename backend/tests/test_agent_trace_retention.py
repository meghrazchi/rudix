"""``agents.traces.purge``: finished runs go after the organization's ``retain_days``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.agents.services import trace_retention
from app.domains.agents.services.trace_retention import purge_expired_traces
from app.models.agent import (
    AgentApproval,
    AgentRun,
    AgentStep,
    AgentToolCall,
    AgentTraceRetentionPolicy,
    AgentTraceShareToken,
)
from app.models.organization import Organization
from app.workers import agent_tasks
from app.workers.celery_app import BEAT_SCHEDULE, TASK_ROUTES

pytestmark = pytest.mark.both_dialects

NOW = datetime(2026, 12, 27, 3, 30, tzinfo=UTC)


async def _org(session: AsyncSession, *, retain_days: int | None, state: str | None = None) -> UUID:
    unique = uuid4().hex
    org = Organization(name=f"Trace retention {unique}", slug=f"trace-retention-{unique}")
    if state is not None:
        org.lifecycle_state = state
    session.add(org)
    await session.flush()
    if retain_days is not None:
        session.add(AgentTraceRetentionPolicy(organization_id=org.id, retain_days=retain_days))
    await session.flush()
    return org.id


async def _run(
    session: AsyncSession,
    org_id: UUID,
    *,
    age_days: int,
    status: str = "completed",
    ended_days: int | None = None,
) -> UUID:
    run = AgentRun(
        organization_id=org_id,
        status=status,
        objective="o",
        created_at=NOW - timedelta(days=age_days),
        completed_at=None if ended_days is None else NOW - timedelta(days=ended_days),
    )
    session.add(run)
    await session.flush()
    step = AgentStep(agent_run_id=run.id, organization_id=org_id, sequence=0, step_name="plan")
    session.add(step)
    await session.flush()
    session.add_all(
        [
            AgentToolCall(
                agent_run_id=run.id,
                agent_step_id=step.id,
                organization_id=org_id,
                call_id=uuid4().hex,
                tool_name="search_documents",
            ),
            AgentApproval(agent_run_id=run.id, organization_id=org_id),
            AgentTraceShareToken(
                agent_run_id=run.id, organization_id=org_id, token_hash=uuid4().hex
            ),
        ]
    )
    await session.flush()
    return run.id


async def _left(session: AsyncSession, org_id: UUID) -> set[UUID]:
    rows = await session.execute(select(AgentRun.id).where(AgentRun.organization_id == org_id))
    return set(rows.scalars().all())


async def test_only_finished_runs_past_the_window_are_deleted(db_session: AsyncSession) -> None:
    org = await _org(db_session, retain_days=30)
    other = await _org(db_session, retain_days=365)
    unset = await _org(db_session, retain_days=None)
    archived = await _org(db_session, retain_days=1, state="read_only")
    old = await _run(db_session, org, age_days=40, ended_days=40)
    await _run(db_session, org, age_days=31, status="failed")
    await _run(db_session, org, age_days=31, status="cancelled")
    keep = {
        await _run(db_session, org, age_days=29),
        await _run(db_session, org, age_days=60, ended_days=5),  # waited, ended lately
        await _run(db_session, org, age_days=90, status="waiting_approval"),
        await _run(db_session, org, age_days=90, status="running"),
        await _run(db_session, org, age_days=90, status="queued"),
    }
    elsewhere = {
        organization: await _run(db_session, organization, age_days=100)
        for organization in (other, unset, archived)
    }
    await db_session.commit()

    counts = await purge_expired_traces(db_session, now=NOW)

    assert counts["runs_deleted"] == 3
    assert counts["organizations_purged"] == 1
    assert await _left(db_session, org) == keep
    for organization, run_id in elsewhere.items():
        assert await _left(db_session, organization) == {run_id}
    for model in (AgentStep, AgentToolCall, AgentApproval, AgentTraceShareToken):
        rows = await db_session.scalar(
            select(func.count()).select_from(model).where(model.agent_run_id == old)
        )
        assert rows == 0
    # A second run finds nothing.
    assert (await purge_expired_traces(db_session, now=NOW))["runs_deleted"] == 0


async def test_a_run_of_the_task_is_bounded(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trace_retention, "MAX_RUNS_PER_BATCH", 2)
    monkeypatch.setattr(settings, "retention_max_batches_per_run", 2)
    first = await _org(db_session, retain_days=10)
    second = await _org(db_session, retain_days=10)
    for _ in range(5):
        await _run(db_session, first, age_days=20)
        await _run(db_session, second, age_days=20)
    await db_session.commit()

    counts = await purge_expired_traces(db_session, now=NOW)
    assert counts == {
        "runs_deleted": 4,
        "batches": 2,
        "organizations_purged": 1,
        "truncated": 1,
    }
    for _ in range(3):
        await purge_expired_traces(db_session, now=NOW)
    assert not await _left(db_session, first)
    assert not await _left(db_session, second)


async def test_retention_can_be_switched_off(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session, retain_days=1)
    run_id = await _run(db_session, org, age_days=20)
    monkeypatch.setattr(settings, "retention_enabled", False)
    assert (await purge_expired_traces(db_session, now=NOW))["runs_deleted"] == 0
    assert await _left(db_session, org) == {run_id}


async def test_the_task_uses_the_maintenance_session(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session, retain_days=1)
    run = await _run(db_session, org, age_days=0)
    run_row = await db_session.get(AgentRun, run)
    assert run_row is not None
    run_row.created_at = datetime.now(UTC) - timedelta(days=3)
    await db_session.commit()

    @asynccontextmanager
    async def _session() -> AsyncIterator[Any]:
        yield db_session

    monkeypatch.setattr("app.db.session.maintenance_session", _session)
    assert (await agent_tasks._purge_traces())["runs_deleted"] == 1
    assert not await _left(db_session, org)


def test_the_task_is_scheduled_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _purge() -> dict[str, int]:
        return {"runs_deleted": 7}

    monkeypatch.setattr(agent_tasks, "_purge_traces", _purge)
    assert agent_tasks.purge_agent_traces.apply().result == {"runs_deleted": 7}
    assert BEAT_SCHEDULE["agents-traces-purge"]["task"] == "agents.traces.purge"
    assert TASK_ROUTES["agents.traces.purge"]["queue"] == settings.celery_task_default_queue
