"""Gives a run back so that it continues later: rate limit, temporary error, end of a task.

The checkpoint stays, the lease is freed, and ``heartbeat_at`` moves to the time the run goes
on, so the stale-run sweep leaves it alone until then. Every kind of wait has a longest pause
and a number of tries without progress; after the last one the run fails and says why.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger, log_connector_event
from app.core.metrics_workers import record_connector_sync_deferred
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.common import SyncRunResult, source_id_str
from app.domains.connectors.services.sync.context import RunContext
from app.domains.connectors.services.sync.errors import SyncStoppedError, describe
from app.domains.connectors.services.sync.pages import load_run
from app.domains.connectors.services.sync.scope import SyncScope
from app.models.connector_sync import ConnectorSyncRun
from app.models.enums import ConnectorSyncRunStatus

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_RUNNING = ConnectorSyncRunStatus.running.value
_CANCELLED = ConnectorSyncRunStatus.cancelled.value


def _doubling(tries: int, *, longest: int) -> int:
    """The pause after ``tries`` tries: the base, then twice as long each time."""
    return int(min(settings.connector_sync_retry_base_seconds * 2 ** min(tries, 20), longest))


class SyncReleases:
    """Every method returns the result for the task, or None when the run was cancelled."""

    def __init__(self, engine: ConnectorSyncEngine) -> None:
        self.engine = engine

    async def rate_limited(
        self, scope: SyncScope, ctx: RunContext, retry_after: int
    ) -> SyncRunResult | None:
        longest = settings.connector_sync_max_wait_seconds
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            tries = run.deferral_count
            if tries >= settings.connector_sync_max_deferrals:
                raise SyncStoppedError(
                    "rate_limited_too_long",
                    "The source kept asking to wait and let nothing through. "
                    "The next sync tries again.",
                )
            pause = _doubling(tries - 1, longest=longest) if tries else 0
            wait = min(max(retry_after, pause), longest)
            result = await self._release(
                session,
                ctx,
                run,
                wait=wait,
                reason="rate_limit",
                values={"deferral_count": tries + 1},
                message="rate limited; re-enqueued",
            )
        return self._announce(ctx, result, "rate_limit")

    async def failed_for_now(
        self, scope: SyncScope, ctx: RunContext, exc: Exception
    ) -> SyncRunResult | None:
        code, message = describe(exc)
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            tries = run.retry_count + 1
            if tries > settings.connector_sync_max_retries:
                raise SyncStoppedError(code, f"{message} Tried {tries} times.")
            result = await self._release(
                session,
                ctx,
                run,
                wait=_doubling(tries - 1, longest=settings.connector_sync_retry_max_seconds),
                reason="error",
                values={
                    "retry_count": tries,
                    "error_details_json": {"code": code},
                    "error_message": message[:500],
                },
                message=message,
            )
        _logger.warning(
            "connector.sync.try_again_later",
            sync_run_id=str(ctx.run_id),
            organization_id=str(ctx.organization_id),
            provider_key=ctx.provider_key,
            error_code=code,
            error=type(exc).__name__,
            attempt=tries,
        )
        return self._announce(ctx, result, "error")

    async def handed_over(self, scope: SyncScope, ctx: RunContext) -> SyncRunResult | None:
        """The task used up its time; the next one continues at the checkpoint."""
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            if run.status == _CANCELLED:
                return None
            await lease.owned_update(
                session,
                run_id=ctx.run_id,
                owner=ctx.owner,
                values={"lease_owner": None, "heartbeat_at": datetime.now(UTC)},
            )
        record_connector_sync_deferred("budget")
        return ctx.result(_RUNNING, error_message="continues in a new task", requeue=1)

    async def _release(
        self,
        session: AsyncSession,
        ctx: RunContext,
        run: ConnectorSyncRun,
        *,
        wait: int,
        reason: str,
        values: dict[str, Any],
        message: str,
    ) -> SyncRunResult | None:
        if run.status == _CANCELLED:
            return None
        resume_at = datetime.now(UTC) + timedelta(seconds=wait)
        await lease.owned_update(
            session,
            run_id=ctx.run_id,
            owner=ctx.owner,
            values={
                "lease_owner": None,
                "heartbeat_at": resume_at,
                "resume_at": resume_at,
                "waiting_reason": reason,
                **values,
            },
        )
        await self.engine._audit(
            session,
            organization_id=ctx.organization_id,
            user_id=None,
            action=ConnectorAuditAction.sync_retry_scheduled.value,
            resource_type="connector_sync_run",
            resource_id=ctx.run_id,
            metadata={
                "sync_job_id": str(ctx.sync_job_id),
                "connection_id": str(ctx.connection_id),
                "external_source_id": source_id_str(run),
                "error_code": reason,
                "retry_after_seconds": wait,
            },
        )
        return ctx.result(_RUNNING, error_message=message, requeue=wait)

    def _announce(
        self, ctx: RunContext, result: SyncRunResult | None, reason: str
    ) -> SyncRunResult | None:
        if result is None:
            return None
        record_connector_sync_deferred(reason)
        log_connector_event(
            event="connector.sync.retry_scheduled",
            provider_key=ctx.provider_key,
            connection_id=str(ctx.connection_id),
            external_source_id=str(ctx.external_source_id) if ctx.external_source_id else None,
            sync_run_id=str(ctx.run_id),
            organization_id=str(ctx.organization_id),
            retry_after_seconds=result.requeue_after_seconds,
            reason=reason,
        )
        return result
