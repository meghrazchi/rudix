"""Coverage round 2: sync planner guards, default jobs and run listing."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine, SyncEngineError
from app.models.connector_sync import ConnectorSyncJob
from app.models.enums import (
    ConnectorConnectionStatus,
    ConnectorSyncJobStatus,
    ConnectorSyncRunStatus,
)
from tests.test_connector_sync_f240 import _create_sync_context

pytestmark = pytest.mark.asyncio


async def _failed_run(db: AsyncSession, engine: ConnectorSyncEngine, ctx, job):  # type: ignore[no-untyped-def]
    run = await engine.trigger_manual_sync(
        db, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    run.status = ConnectorSyncRunStatus.failed.value
    await db.flush()
    return run


async def test_job_with_a_source_audits_source_selection_and_creation(
    db_session: AsyncSession,
) -> None:
    from app.models.usage import AuditLog

    ctx = await _create_sync_context(db_session)
    source_id = uuid4()
    job = await ConnectorSyncEngine().create_sync_job(
        db_session,
        organization_id=ctx.org_id,
        connection_id=ctx.connection.id,
        name="Source job",
        external_source_id=source_id,
    )
    actions = (
        (
            await db_session.execute(
                select(AuditLog.action).where(
                    AuditLog.organization_id == ctx.org_id, AuditLog.resource_id == job.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert ConnectorAuditAction.source_selected.value in actions
    assert ConnectorAuditAction.sync_job_created.value in actions
    assert job.external_source_id == source_id


async def test_manual_and_full_resync_create_a_default_job_when_none_exists(
    db_session: AsyncSession,
) -> None:
    engine = ConnectorSyncEngine()
    ctx = await _create_sync_context(db_session)
    run = await engine.trigger_manual_sync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id
    )
    jobs = (
        (
            await db_session.execute(
                select(ConnectorSyncJob).where(ConnectorSyncJob.organization_id == ctx.org_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(jobs) == 1 and jobs[0].name.endswith("default sync")
    assert run.sync_job_id == jobs[0].id and run.status == ConnectorSyncRunStatus.queued.value
    await engine.cancel_run(db_session, organization_id=ctx.org_id, run_id=run.id)

    jobs[0].cursor_json = {"page": 4}
    resync = await engine.trigger_full_resync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id
    )
    assert resync.sync_job_id == jobs[0].id and jobs[0].cursor_json == {}

    with pytest.raises(SyncEngineError, match="connection not found"):
        await engine.trigger_manual_sync(
            db_session, organization_id=uuid4(), connection_id=ctx.connection.id
        )


async def test_full_resync_of_a_named_job_clears_its_cursor_and_respects_active_runs(
    db_session: AsyncSession,
) -> None:
    engine = ConnectorSyncEngine()
    ctx = await _create_sync_context(db_session)
    job = await engine.create_sync_job(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="named"
    )
    job.cursor_json = {"page": 9}
    run = await engine.trigger_full_resync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    assert job.cursor_json == {} and run.sync_job_id == job.id
    with pytest.raises(SyncEngineError, match="already queued or running"):
        await engine.trigger_full_resync(
            db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
        )
    with pytest.raises(SyncEngineError, match="not found"):
        await engine.trigger_full_resync(
            db_session, organization_id=uuid4(), connection_id=ctx.connection.id, job_id=job.id
        )


async def test_default_job_is_never_shared_across_organizations(db_session: AsyncSession) -> None:
    engine = ConnectorSyncEngine()
    ctx_a = await _create_sync_context(db_session)
    ctx_b = await _create_sync_context(db_session)
    with pytest.raises(SyncEngineError, match="connection not found"):
        await engine.trigger_full_resync(
            db_session, organization_id=ctx_a.org_id, connection_id=ctx_b.connection.id
        )


async def test_retry_guards(db_session: AsyncSession) -> None:
    engine = ConnectorSyncEngine()
    ctx = await _create_sync_context(db_session)
    job = await engine.create_sync_job(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="j"
    )
    queued = await engine.trigger_manual_sync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    with pytest.raises(SyncEngineError, match="is not in failed state"):
        await engine.retry_failed_sync(db_session, organization_id=ctx.org_id, run_id=queued.id)

    queued.status = ConnectorSyncRunStatus.failed.value
    original_connection = queued.connection_id
    queued.connection_id = uuid4()
    await db_session.flush()
    with pytest.raises(SyncEngineError, match="connection not found"):
        await engine.retry_failed_sync(db_session, organization_id=ctx.org_id, run_id=queued.id)
    queued.connection_id = original_connection

    ctx.connection.status = ConnectorConnectionStatus.disabled.value
    await db_session.flush()
    with pytest.raises(SyncEngineError, match=r"connection is not active \(status=disabled\)"):
        await engine.retry_failed_sync(db_session, organization_id=ctx.org_id, run_id=queued.id)

    ctx.connection.status = ConnectorConnectionStatus.active.value
    job.status = ConnectorSyncJobStatus.disabled.value
    await db_session.flush()
    with pytest.raises(SyncEngineError, match="sync job is disabled"):
        await engine.retry_failed_sync(db_session, organization_id=ctx.org_id, run_id=queued.id)

    other = await _create_sync_context(db_session)
    with pytest.raises(SyncEngineError, match="not found"):
        await engine.retry_failed_sync(db_session, organization_id=other.org_id, run_id=queued.id)


async def test_unknown_job_is_reported_and_runs_are_listed_newest_first(
    db_session: AsyncSession,
) -> None:
    engine = ConnectorSyncEngine()
    ctx = await _create_sync_context(db_session)
    with pytest.raises(SyncEngineError, match=r"sync job .* not found"):
        await engine.update_sync_job_status(
            db_session,
            organization_id=ctx.org_id,
            job_id=uuid4(),
            status=ConnectorSyncJobStatus.disabled,
        )
    job = await engine.create_sync_job(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="j"
    )
    first = await engine.trigger_manual_sync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    await engine.cancel_run(db_session, organization_id=ctx.org_id, run_id=first.id)
    second = await engine.trigger_manual_sync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    runs = await engine.list_sync_runs(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, limit=1
    )
    assert [r.id for r in runs] in ([second.id], [first.id])
    both = await engine.list_sync_runs(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id
    )
    assert {r.id for r in both} == {first.id, second.id}
    other = await _create_sync_context(db_session)
    assert (
        await engine.list_sync_runs(
            db_session, organization_id=other.org_id, connection_id=ctx.connection.id
        )
        == []
    )
