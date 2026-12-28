"""Coverage round 2: sync runner pre-flight failures, completion guards and writer error paths."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import LoopState, RunContext
from app.domains.connectors.services.sync.scope import SharedSessionScope
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.models.connector_credential import ConnectorCredential
from app.models.enums import (
    ConnectorConnectionStatus,
    ConnectorSyncRunStatus,
    ExternalItemType,
)
from app.models.usage import AuditLog
from tests.test_connector_sync_f240 import (
    StubAdapter,
    _create_sync_context,
    _engine_with_adapter,
)

pytestmark = pytest.mark.asyncio


async def _queued_run(db: AsyncSession, engine: ConnectorSyncEngine, ctx):  # type: ignore[no-untyped-def]
    job = await engine.create_sync_job(
        db, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="j"
    )
    return await engine.trigger_manual_sync(
        db, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )


def _credential(ctx, *, status: str) -> ConnectorCredential:  # type: ignore[no-untyped-def]
    return ConnectorCredential(
        organization_id=ctx.org_id,
        connection_id=ctx.connection.id,
        auth_type="api_token",
        encrypted_payload="dummy",
        encryption_key_id="k1",
        encryption_algorithm="AES-GCM",
        secret_fingerprint="f" * 64,
        scopes_json=[],
        metadata_json={},
        version=1,
        is_current=True,
        status=status,
    )


async def test_run_without_its_job_fails_with_a_clear_message(db_session: AsyncSession) -> None:
    engine = _engine_with_adapter(StubAdapter())
    ctx = await _create_sync_context(db_session)
    run = await _queued_run(db_session, engine, ctx)
    run.sync_job_id = uuid4()
    await db_session.flush()
    result = await engine.run_sync(db_session, sync_run_id=run.id, organization_id=ctx.org_id)
    assert result.status == "failed" and result.error_message == "sync job not found"


async def test_run_on_an_inactive_connection_fails_with_a_stable_error_code(
    db_session: AsyncSession,
) -> None:
    engine = _engine_with_adapter(StubAdapter())
    ctx = await _create_sync_context(db_session)
    run = await _queued_run(db_session, engine, ctx)
    ctx.connection.status = ConnectorConnectionStatus.disabled.value
    await db_session.flush()
    result = await engine.run_sync(db_session, sync_run_id=run.id, organization_id=ctx.org_id)
    assert result.status == "failed"
    assert result.error_message == "connection is not active (status=disabled)"
    await db_session.refresh(run)
    assert run.error_details_json["code"] == "connection_not_active"


async def test_revoked_credential_stops_the_run(db_session: AsyncSession) -> None:
    engine = _engine_with_adapter(StubAdapter())
    ctx = await _create_sync_context(db_session)
    run = await _queued_run(db_session, engine, ctx)
    db_session.add(_credential(ctx, status="revoked"))
    await db_session.flush()
    result = await engine.run_sync(db_session, sync_run_id=run.id, organization_id=ctx.org_id)
    assert result.status == "failed" and result.error_message == "credential has been revoked"


async def test_undecryptable_credential_fails_without_leaking_the_payload(
    db_session: AsyncSession,
) -> None:
    engine = _engine_with_adapter(StubAdapter())
    ctx = await _create_sync_context(db_session)
    run = await _queued_run(db_session, engine, ctx)
    db_session.add(_credential(ctx, status="active"))
    await db_session.flush()
    engine.credential_vault.decrypt = MagicMock(side_effect=ValueError("wrong master key"))
    result = await engine.run_sync(db_session, sync_run_id=run.id, organization_id=ctx.org_id)
    assert result.status == "failed"
    assert result.error_message == "credential decryption failed: wrong master key"
    assert "dummy" not in (result.error_message or "")


def _runner_ctx(run: Any, owner: str) -> RunContext:
    return RunContext(
        run_id=run.id,
        organization_id=run.organization_id,
        connection_id=run.connection_id,
        sync_job_id=run.sync_job_id,
        owner=owner,
        adapter=None,
        decrypted={},
        provider_key="stub",
        provider_source_id=None,
        external_source_id=None,
        incremental=False,
        has_credential=False,
        state=LoopState(cursor={}, items_seen=3, pages_committed=1),
    )


async def test_completion_respects_a_cancelled_run_and_a_lost_lease(
    db_session: AsyncSession,
) -> None:
    engine = _engine_with_adapter(StubAdapter())
    ctx = await _create_sync_context(db_session)
    run = await _queued_run(db_session, engine, ctx)
    scope = SharedSessionScope(db_session)

    run.status = ConnectorSyncRunStatus.cancelled.value
    await db_session.flush()
    cancelled = await engine.runner._complete(scope, _runner_ctx(run, "worker-1"))
    assert cancelled.status == "cancelled"
    assert cancelled.error_message == "Cancelled mid-sync"
    assert cancelled.items_seen == 3 and cancelled.pages_committed == 1

    run.status = ConnectorSyncRunStatus.running.value
    run.lease_owner = "someone-else"
    await db_session.flush()
    with pytest.raises(lease.LeaseLostError):
        await engine.runner._complete(scope, _runner_ctx(run, "worker-1"))


async def test_rate_limit_failure_schedules_a_retry_and_audits_it(
    db_session: AsyncSession,
) -> None:
    engine = _engine_with_adapter(StubAdapter())
    ctx = await _create_sync_context(db_session)
    run = await _queued_run(db_session, engine, ctx)
    result = await engine.writer.fail_run(
        db_session,
        run,
        "provider throttled us",
        error_code="rate_limit",
        error_details={"retry_after_seconds": 120},
    )
    assert result.status == "failed"
    assert run.error_details_json == {"code": "rate_limit", "retry_after_seconds": 120}
    audit = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.organization_id == ctx.org_id, AuditLog.resource_id == run.id
                )
            )
        )
        .scalars()
        .all()
    )
    retry_rows = [a for a in audit if a.action.endswith("retry_scheduled")]
    assert len(retry_rows) == 1
    assert retry_rows[0].metadata_json["retry_after_seconds"] == 120
    assert any(a.action.endswith("failed") for a in audit)


async def test_ingestion_stops_when_the_external_item_row_is_missing() -> None:
    engine = ConnectorSyncEngine()
    engine.ingestion_bridge = MagicMock(ingest_item=AsyncMock())
    session = AsyncMock()
    lookup = MagicMock()
    lookup.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=lookup)
    run = MagicMock(organization_id=uuid4(), connection_id=uuid4())
    connection = MagicMock(id=run.connection_id, created_by_user_id=uuid4())
    item = MagicMock(
        item_type=ExternalItemType.cloud_file,
        provider_item_id="p-1",
        mime_type="text/plain",
        title="Doc",
    )
    adapter = MagicMock(
        download_file_content=AsyncMock(return_value=(b"text", "doc.txt", "text/plain"))
    )
    result = await engine._maybe_ingest_file_item(
        session,
        run=run,
        connection=connection,
        adapter=adapter,
        norm_item=item,
        decrypted_credential={},
    )
    assert result is None
    engine.ingestion_bridge.ingest_item.assert_not_awaited()
