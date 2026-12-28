"""Sync run lifecycle: lease, page loop, tombstones, completion, failure (R06-11).

``run_sync`` takes a session factory (the worker: one transaction per unit of work, see
``scope.py``) or a session the caller holds (single transaction, the 0.5 behaviour). A run
that is ``running`` with a checkpoint continues from ``checkpoint_cursor`` with its
persisted counters, so a worker restart or a re-enqueue resumes instead of starting over.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.application.realtime.publisher import record_realtime_event
from app.core.config import settings
from app.core.logging import get_logger, log_connector_event
from app.core.metrics_workers import record_connector_sync_deferred
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.services.provider_adapter import ConnectorAdapterNotFoundError
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.domains.connectors.services.setup_schema import missing_settings
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.common import SyncRunResult, source_id_str
from app.domains.connectors.services.sync.context import (
    BudgetSpentError,
    LoopState,
    RunContext,
    task_budget_seconds,
)
from app.domains.connectors.services.sync.deletions import SyncDeletions
from app.domains.connectors.services.sync.errors import SyncStoppedError, describe, is_temporary
from app.domains.connectors.services.sync.fetcher import RateLimitDeferred, provider_source_id
from app.domains.connectors.services.sync.pages import SyncPager, load_run
from app.domains.connectors.services.sync.pending import PendingDownloads
from app.domains.connectors.services.sync.pulse import Pulse
from app.domains.connectors.services.sync.recheck import AccessRecheck
from app.domains.connectors.services.sync.releases import SyncReleases
from app.domains.connectors.services.sync.schedule import full_pass_requested
from app.domains.connectors.services.sync.scope import SessionFactory, SyncScope, make_scope
from app.domains.realtime.events import connector_sync_event
from app.models.connector import ConnectorConnection
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun
from app.models.enums import (
    ConnectorAuthType,
    ConnectorConnectionStatus,
    ConnectorCredentialStatus,
    ConnectorSyncRunStatus,
)

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_FINISHED = (ConnectorSyncRunStatus.completed.value, ConnectorSyncRunStatus.failed.value)


def _run_result(
    run: ConnectorSyncRun,
    status: str,
    *,
    error_message: str | None = None,
    requeue_after_seconds: int | None = None,
) -> SyncRunResult:
    return SyncRunResult(
        sync_run_id=run.id,
        status=status,
        items_seen=run.items_seen or 0,
        items_upserted=run.items_upserted or 0,
        items_deleted=run.items_deleted or 0,
        cursor_after=dict(run.cursor_after_json or {}),
        error_message=error_message,
        requeue_after_seconds=requeue_after_seconds,
        pages_committed=run.pages_committed or 0,
    )


async def _record_sync_status(session: AsyncSession, run: ConnectorSyncRun) -> None:
    """The lease is a Core ``UPDATE`` the ORM observer cannot see (R07-07)."""
    if not settings.realtime_events_enabled:
        return
    creator_id = (
        await session.execute(
            select(ConnectorConnection.created_by_user_id).where(
                ConnectorConnection.id == run.connection_id
            )
        )
    ).scalar_one_or_none()
    record_realtime_event(
        session,
        connector_sync_event(
            organization_id=run.organization_id,
            connection_id=run.connection_id,
            run_id=run.id,
            status=run.status,
            creator_id=creator_id,
        ),
    )


def _missing_setup(
    registry: ProviderRegistry, provider_key: str | None, settings_: dict
) -> list[str]:
    """What the admin has not chosen yet; only for connectors with a list to choose from."""
    registration = registry.get(provider_key) if provider_key else None
    if registration is None or registration.source_field is None:
        return []
    return missing_settings(registration, settings_)


class SyncRunner:
    def __init__(self, engine: ConnectorSyncEngine) -> None:
        self.engine = engine
        self.pager = SyncPager(engine)
        self.pending = PendingDownloads(engine, self.pager)
        self.deletions = SyncDeletions(engine, self.pager)
        self.recheck = AccessRecheck(engine)
        self.releases = SyncReleases(engine)

    async def run_sync(
        self,
        session_or_factory: AsyncSession | SessionFactory,
        *,
        sync_run_id: UUID,
        organization_id: UUID,
        lease_owner: str | None = None,
    ) -> SyncRunResult:
        scope = make_scope(session_or_factory)
        owner = lease_owner or f"inline:{uuid4().hex}"
        async with scope.transaction() as session:
            started = await self._start(session, sync_run_id, organization_id, owner)
        if isinstance(started, SyncRunResult):
            return started
        try:
            return await self._execute(scope, started)
        except lease.LeaseLostError:
            record_connector_sync_deferred("lease_lost")
            _logger.warning(
                "connector.sync.lease_lost",
                sync_run_id=str(sync_run_id),
                organization_id=str(organization_id),
            )
            return started.result("lease_lost", error_message="lease taken by another worker")

    # -- start ----------------------------------------------------------------------

    async def _start(
        self, session: AsyncSession, run_id: UUID, organization_id: UUID, owner: str
    ) -> RunContext | SyncRunResult:
        """Lease the run and resolve the job, connection, credential, and adapter."""
        engine = self.engine
        run = await engine._require_sync_run(session, organization_id, run_id)
        if run.status == ConnectorSyncRunStatus.cancelled.value:
            return SyncRunResult(
                sync_run_id=run.id,
                status="cancelled",
                items_seen=0,
                items_upserted=0,
                items_deleted=0,
                cursor_after={},
                error_message="Run was cancelled before it started",
            )
        if run.status in _FINISHED:
            return _run_result(run, run.status, error_message="run already finished")
        now = datetime.now(UTC)
        cap = await lease.over_cap(session, run, now)
        if cap is not None:
            record_connector_sync_deferred(cap)
            _logger.info("connector.sync.cap_deferred", sync_run_id=str(run.id), reason=cap)
            pause = timedelta(seconds=settings.connector_sync_cap_retry_seconds)
            await lease.hold_for_cap(session, run_id=run.id, until=now + pause)
            return _run_result(
                run,
                run.status,
                error_message=f"deferred: {cap}",
                requeue_after_seconds=settings.connector_sync_cap_retry_seconds,
            )
        was_queued = run.status == ConnectorSyncRunStatus.queued.value
        if not await lease.try_lease(session, run_id=run.id, owner=owner, now=now):
            record_connector_sync_deferred("lease_held")
            return _run_result(run, run.status, error_message="run is leased by another worker")
        await session.refresh(run)
        await _record_sync_status(session, run)
        if run.resume_count > settings.connector_sync_max_resumes:
            return await engine._fail_run(
                session,
                run,
                f"The sync was interrupted {run.resume_count} times at the same place.",
                error_code="worker_lost",
            )
        if was_queued:
            await engine._audit(
                session,
                organization_id=organization_id,
                user_id=None,
                action=ConnectorAuditAction.sync_started.value,
                resource_type="connector_sync_run",
                resource_id=run.id,
                metadata={
                    "sync_job_id": str(run.sync_job_id),
                    "connection_id": str(run.connection_id),
                    "external_source_id": source_id_str(run),
                    "trigger_type": run.trigger_type,
                },
            )
        started = await self._resolve(session, run, owner, resumed=not was_queued)
        if isinstance(started, SyncRunResult):
            await engine.access.expire_without_reading(session, run)
        return started

    async def _resolve(
        self, session: AsyncSession, run: ConnectorSyncRun, owner: str, *, resumed: bool
    ) -> RunContext | SyncRunResult:
        engine = self.engine
        organization_id = run.organization_id
        job = await self._load_job(session, run)
        if job is None:
            return await engine._fail_run(session, run, "sync job not found")
        connection = job.connection
        if connection.status != ConnectorConnectionStatus.active.value:
            return await engine._fail_run(
                session,
                run,
                f"connection is not active (status={connection.status})",
                error_code="connection_not_active",
            )
        has_credential = connection.provider.auth_type != ConnectorAuthType.none.value
        decrypted: dict = {}
        if has_credential:
            credential = await engine.repository.get_current_credential(
                session, organization_id=organization_id, connection_id=connection.id
            )
            if credential is None:
                return await engine._fail_run(session, run, "no credential found for connection")
            if credential.status == ConnectorCredentialStatus.revoked.value:
                return await engine._fail_run(session, run, "credential has been revoked")
            credential = await engine._refresh_oauth_if_needed(
                session,
                connection=connection,
                credential=credential,
                organization_id=organization_id,
            )
            try:
                decrypted = engine.credential_vault.decrypt(credential)
            except Exception as exc:
                return await engine._fail_run(session, run, f"credential decryption failed: {exc}")
        try:
            adapter = engine.adapter_registry.require(connection.provider.key)
        except ConnectorAdapterNotFoundError as exc:
            return await engine._fail_run(session, run, str(exc), error_code="adapter_not_found")

        cursor_before = dict(run.cursor_before_json or {})
        incremental = bool(cursor_before) and hasattr(adapter, "delta_sync")
        state = LoopState.from_run(run, start_cursor=cursor_before if incremental else {})
        if resumed:
            _logger.info(
                "connector.sync.resumed",
                sync_run_id=str(run.id),
                organization_id=str(organization_id),
                pages_committed=state.pages_committed,
                from_checkpoint=state.resumed,
            )
        return RunContext(
            run_id=run.id,
            organization_id=organization_id,
            connection_id=run.connection_id,
            sync_job_id=run.sync_job_id,
            owner=owner,
            adapter=adapter,
            decrypted=decrypted,
            provider_key=connection.provider.key,
            provider_source_id=provider_source_id(job),
            external_source_id=run.external_source_id,
            incremental=incremental,
            has_credential=has_credential,
            state=state,
        )

    async def _load_job(self, session: AsyncSession, run: ConnectorSyncRun) -> Any:
        job_result = await session.execute(
            select(ConnectorSyncJob)
            .options(
                selectinload(ConnectorSyncJob.connection).selectinload(
                    ConnectorConnection.provider
                ),
                selectinload(ConnectorSyncJob.external_source),
            )
            .where(ConnectorSyncJob.id == run.sync_job_id)
        )
        return job_result.scalar_one_or_none()

    # -- execution --------------------------------------------------------------------

    async def _execute(self, scope: SyncScope, ctx: RunContext) -> SyncRunResult:
        try:
            if not scope.shared:
                ctx.budget_seconds = task_budget_seconds()
            async with Pulse(scope, ctx):
                finished = await self._work(scope, ctx)
            if finished:
                return await self._complete(scope, ctx)
            result: SyncRunResult | None = None
        except (lease.LeaseLostError, SoftTimeLimitExceeded):
            raise  # the task gives the run back
        except Exception as exc:
            result = await self._interrupted(scope, ctx, exc)
        return result or await self._cancelled(scope, ctx)

    async def _work(self, scope: SyncScope, ctx: RunContext) -> bool:
        """Everything before the completion; False when the run was cancelled."""
        missing = _missing_setup(self.engine.provider_registry, ctx.provider_key, ctx.decrypted)
        if missing:
            # Here, not before the run begins: a run that stops still ends rights that were lost.
            raise SyncStoppedError(
                "setup_incomplete", f"Choose what to sync first ({', '.join(missing)})."
            )
        if not await self.pager.run_pages(scope, ctx):
            return False
        if not ctx.incremental and not await self.deletions.run(scope, ctx):
            return False
        # Before the groups: a file can have a new group as its reader.
        await self.recheck.run(scope, ctx)
        await self.engine.access.refresh_groups(scope, ctx)
        return await self.pending.run(scope, ctx)

    async def _interrupted(
        self, scope: SyncScope, ctx: RunContext, exc: Exception
    ) -> SyncRunResult | None:
        """Continue later when that can help, fail when it cannot; None when cancelled."""
        try:
            if isinstance(exc, BudgetSpentError):
                return await self.releases.handed_over(scope, ctx)
            if isinstance(exc, RateLimitDeferred):
                return await self.releases.rate_limited(scope, ctx, exc.retry_after_seconds)
            if is_temporary(exc):
                return await self.releases.failed_for_now(scope, ctx, exc)
        except SyncStoppedError as stopped:
            exc = stopped
        code, message = describe(exc)
        details = {"reason": type(exc).__name__} if code == "permission_denied" else None
        if code != "auth_error":
            await self.recheck.after_failure(scope, ctx)
        await self.engine.access.after_failure(scope, ctx, signed_in=code != "auth_error")
        return await self._fail(
            scope, ctx, message, code, details=details, mark_connection=code == "auth_error"
        )

    async def _complete(self, scope: SyncScope, ctx: RunContext) -> SyncRunResult:
        engine = self.engine
        state = ctx.state
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            if run.status == ConnectorSyncRunStatus.cancelled.value:
                return ctx.result("cancelled", error_message="Cancelled mid-sync")
            if run.lease_owner != ctx.owner:
                raise lease.LeaseLostError(str(ctx.run_id))
            result = await engine._complete_run(
                session,
                run,
                items_seen=state.items_seen,
                items_upserted=state.items_upserted,
                items_deleted=state.items_deleted,
                cursor_after=state.cursor_after,
            )
            job = await session.get(ConnectorSyncJob, run.sync_job_id)
            if job is not None and not ctx.incremental and not full_pass_requested(job):
                job.last_full_run_at = datetime.now(UTC)
            await self._record_success(session, run=run, job=job, result=result)
            if job is not None and not ctx.incremental:
                engine.scheduler.plan_confirmation(session, job, run)
        return result

    async def _record_success(
        self,
        session: AsyncSession,
        *,
        run: ConnectorSyncRun,
        job: ConnectorSyncJob | None,
        result: SyncRunResult,
    ) -> None:
        now = datetime.now(UTC)
        connection = run.connection
        if job is not None:
            job.last_run_at = now
            job.cursor_json = result.cursor_after
            job.error_message = None
        connection.last_sync_at = now
        await session.flush()
        await self.engine._audit(
            session,
            organization_id=run.organization_id,
            user_id=None,
            action=ConnectorAuditAction.sync_succeeded.value,
            resource_type="connector_sync_run",
            resource_id=run.id,
            metadata={
                "sync_job_id": str(run.sync_job_id),
                "connection_id": str(connection.id),
                "items_seen": result.items_seen,
                "items_upserted": result.items_upserted,
                "items_deleted": result.items_deleted,
                "trigger_type": run.trigger_type,
            },
        )
        fields: dict[str, Any] = {
            "provider_key": getattr(getattr(connection, "provider", None), "key", None),
            "connection_id": str(connection.id),
            "external_source_id": source_id_str(run),
            "sync_run_id": str(run.id),
            "organization_id": str(run.organization_id),
            "items_seen": result.items_seen,
            "items_upserted": result.items_upserted,
            "items_deleted": result.items_deleted,
        }
        log_connector_event(event="connector.sync.completed", **fields)
        _logger.info("connector.sync.completed", pages_committed=result.pages_committed, **fields)

    async def _cancelled(self, scope: SyncScope, ctx: RunContext) -> SyncRunResult:
        """Stop a cancelled run: the committed pages and checkpoint stay, the lease is freed."""
        async with scope.transaction() as session:
            await session.execute(
                update(ConnectorSyncRun)
                .where(ConnectorSyncRun.id == ctx.run_id, ConnectorSyncRun.lease_owner == ctx.owner)
                .values(lease_owner=None, heartbeat_at=datetime.now(UTC))
                .execution_options(synchronize_session=False)
            )
        _logger.info(
            "connector.sync.cancelled",
            sync_run_id=str(ctx.run_id),
            organization_id=str(ctx.organization_id),
            pages_committed=ctx.state.pages_committed,
            items_seen=ctx.state.items_seen,
        )
        return ctx.result("cancelled", error_message="Cancelled mid-sync")

    async def _fail(
        self,
        scope: SyncScope,
        ctx: RunContext,
        message: str,
        code: str,
        *,
        details: dict | None = None,
        mark_connection: bool = False,
    ) -> SyncRunResult:
        engine = self.engine
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            if run.status == ConnectorSyncRunStatus.cancelled.value:
                return ctx.result("cancelled", error_message="Cancelled mid-sync")
            if mark_connection:
                await engine._mark_connection_error(session, run.connection, message)
            return await engine._fail_run(
                session, run, message, error_code=code, error_details=details
            )
