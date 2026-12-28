"""Tries downloads again that failed or had to wait, at the end of a run.

A page leaves an item behind when the provider was rate limited or the sign-in expired, and
when the download or the ingestion failed. Without this step an update would be lost: the item
already has its new hash, so the provider's next changes do not name it again. Each item has its
own transaction. A rate limit defers the run like a page would; the items stay marked.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.repositories.connectors import normalized_item
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import RunContext
from app.domains.connectors.services.sync.errors import is_temporary
from app.domains.connectors.services.sync.fetcher import RateLimitDeferred
from app.domains.connectors.services.sync.pages import SyncPager, is_cancelled_now, load_run
from app.domains.connectors.services.sync.scope import SyncScope
from app.models.connector import ExternalItem
from app.models.connector_sync import ConnectorSyncRun

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_BATCH = 50
# Downloads that fail in a row before the source counts as not available.
_OUTAGE_DOWNLOADS = 5


class PendingDownloads:
    def __init__(self, engine: ConnectorSyncEngine, pager: SyncPager) -> None:
        self.engine = engine
        self.pager = pager

    async def run(self, scope: SyncScope, ctx: RunContext) -> bool:
        """Try every waiting item once; False when the run was cancelled."""
        after: UUID | None = None
        while item_ids := await self._next_batch(scope, ctx, after):
            if await is_cancelled_now(scope, ctx):
                return False
            for item_id in item_ids:
                ctx.check_budget()
                await self._ingest(scope, ctx, item_id)
                ctx.count_download()
                if ctx.failed_downloads >= _OUTAGE_DOWNLOADS:
                    raise ConnectorProviderUnavailableError(
                        "The source stopped answering while files were read."
                    )
            after = item_ids[-1]
        return True

    async def _next_batch(
        self, scope: SyncScope, ctx: RunContext, after: UUID | None
    ) -> list[UUID]:
        async with scope.transaction() as session:
            started = await session.scalar(
                select(ConnectorSyncRun.created_at).where(ConnectorSyncRun.id == ctx.run_id)
            )
            rows = await session.scalars(
                select(ExternalItem.id)
                .where(
                    ExternalItem.organization_id == ctx.organization_id,
                    ExternalItem.connection_id == ctx.connection_id,
                    ExternalItem.ingest_pending_at.is_not(None),
                    ExternalItem.ingest_attempts < settings.connector_ingest_max_attempts,
                    ExternalItem.deleted_at.is_(None),
                    # What failed in this run waits for the next one.
                    or_(
                        ExternalItem.ingest_attempts == 0,
                        ExternalItem.ingest_pending_at < started,
                    ),
                    *((ExternalItem.id > after,) if after is not None else ()),
                )
                .order_by(ExternalItem.id)
                .limit(_BATCH)
            )
            return list(rows)

    async def _ingest(self, scope: SyncScope, ctx: RunContext, item_id: UUID) -> None:
        try:
            await self._ingest_once(scope, ctx, item_id)
            return
        except (lease.LeaseLostError, RateLimitDeferred):
            raise
        except ConnectorAuthError:
            refreshed = (
                await self.pager.refresh_credential(scope, ctx) if ctx.has_credential else None
            )
        except Exception as exc:
            if is_temporary(exc):
                raise
            await self._left_out(scope, ctx, item_id, type(exc).__name__)
            return
        if refreshed is not None:
            ctx.decrypted = refreshed
            try:
                await self._ingest_once(scope, ctx, item_id)
                return
            except ConnectorAuthError:
                pass
        await self._left_out(scope, ctx, item_id, "ConnectorAuthError")

    async def _left_out(
        self, scope: SyncScope, ctx: RunContext, item_id: UUID, reason: str
    ) -> None:
        """The listing worked but this item needs another sign-in or cannot be stored: count
        it and go on."""
        async with scope.transaction() as session:
            await session.execute(
                update(ExternalItem)
                .where(ExternalItem.id == item_id)
                .values(
                    ingest_attempts=ExternalItem.ingest_attempts + 1,
                    ingest_pending_at=datetime.now(UTC),
                )
            )
            ctx.state.items_skipped += 1
            await self._advance(session, ctx)
        ctx.advance()
        _logger.warning(
            "connector.sync.download_refused",
            sync_run_id=str(ctx.run_id),
            organization_id=str(ctx.organization_id),
            provider_key=ctx.provider_key,
            reason=reason,
        )

    async def _advance(self, session: AsyncSession, ctx: RunContext) -> None:
        values = {
            **lease.progress_values(datetime.now(UTC)),
            "items_skipped": ctx.state.items_skipped,
        }
        if ctx.download_error is not None:
            # Not a progress: a source that is down must reach the limit of tries.
            values = {k: values[k] for k in ("heartbeat_at", "items_skipped")}
        await lease.owned_update(session, run_id=ctx.run_id, owner=ctx.owner, values=values)

    async def _ingest_once(self, scope: SyncScope, ctx: RunContext, item_id: UUID) -> None:
        try:
            async with scope.transaction() as session:
                await self._write(session, ctx, item_id)
            ctx.advance()
        except ConnectorRateLimitError as exc:
            raise RateLimitDeferred(max(int(exc.retry_after_seconds), 1)) from exc

    async def _write(self, session: AsyncSession, ctx: RunContext, item_id: UUID) -> None:
        run = await load_run(session, ctx)
        item = await session.get_one(ExternalItem, item_id)
        found: list[ItemAccess] = []
        pending = await self.engine._maybe_ingest_file_item(
            session,
            run=run,
            connection=run.connection,
            adapter=ctx.adapter,
            norm_item=normalized_item(item, provider_key=ctx.provider_key or ""),
            decrypted_credential=ctx.decrypted,
            on_failure=ctx.download_failed,
            on_access=found.append,
        )
        for access in found:
            await self.engine.access.narrow_stored(session, run, item.id, access)
        if pending is not None:
            await self.engine.writer.enqueue_document(session, run, *pending)
        await self._advance(session, ctx)
        _logger.info(
            "connector.sync.download_retried",
            sync_run_id=str(ctx.run_id),
            organization_id=str(ctx.organization_id),
            provider_key=ctx.provider_key,
            waiting=item.ingest_pending_at is not None,
        )
