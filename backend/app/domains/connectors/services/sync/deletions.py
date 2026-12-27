"""Removes what a full pass did not see, and holds back when far too much is missing.

A listing can be cut short without an error: a source answers with an empty first page, a
filter breaks, an account loses its view. When a full pass misses at least
``CONNECTOR_SYNC_DELETE_GUARD_PERCENT`` of the live items (and more than a handful), nothing is
removed. A second full pass follows, and only items missing from both are removed.
Providers whose listing is no complete inventory are asked about each item (``missing.py``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import RunContext, finalize_checkpoint
from app.domains.connectors.services.sync.missing import MissingItems
from app.domains.connectors.services.sync.pages import SyncPager, is_cancelled_now, load_run
from app.domains.connectors.services.sync.scope import SyncScope
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_DECISION = "deletions"


def _too_many(missing: int, live: int) -> bool:
    percent = settings.connector_sync_delete_guard_percent
    if percent == 0 or missing < settings.connector_sync_delete_guard_min_items:
        return False
    return missing * 100 >= live * percent


class SyncDeletions:
    def __init__(self, engine: ConnectorSyncEngine, pager: SyncPager) -> None:
        self.engine = engine
        self.missing = MissingItems(engine, pager)

    async def run(self, scope: SyncScope, ctx: RunContext) -> bool:
        """Remove what may be removed; False when the run was cancelled."""
        if _DECISION not in ctx.state.notes:
            if await is_cancelled_now(scope, ctx):
                return False
            await self._decide(scope, ctx)
        decision = ctx.state.notes[_DECISION]
        earlier = UUID(decision["also_unseen_by"]) if decision["also_unseen_by"] else None
        if decision["remove"] and getattr(ctx.adapter, "listing_may_omit", False) is True:
            return await self.missing.run(scope, ctx, earlier)
        batch = settings.connector_sync_tombstone_batch_size
        while decision["remove"]:
            if await is_cancelled_now(scope, ctx):
                return False
            ctx.check_budget()
            if await self._remove_batch(scope, ctx, batch, earlier) < batch:
                break
        return True

    async def _remove_batch(
        self, scope: SyncScope, ctx: RunContext, batch: int, earlier: UUID | None
    ) -> int:
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            count = await self.engine.differ.tombstone_unseen_batch(
                session, run=run, limit=batch, also_unseen_by=earlier
            )
            now = datetime.now(UTC)
            deleted = ctx.state.items_deleted + count
            # A resumed run asks again; finding nothing is no progress and must not reset the
            # number of interruptions.
            alive = lease.progress_values(now) if count else {"heartbeat_at": now}
            values = {"items_deleted": deleted, **alive}
            await lease.owned_update(session, run_id=ctx.run_id, owner=ctx.owner, values=values)
        ctx.state.items_deleted = deleted
        if count:
            ctx.advance()
        return count

    async def _decide(self, scope: SyncScope, ctx: RunContext) -> None:
        """Decide once per run and keep it with the checkpoint: after a restart fewer items
        are missing, and the same question could get another answer."""
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            job = await session.get(ConnectorSyncJob, run.sync_job_id)
            earlier = job.deletions_held_run_id if job is not None else None
            if earlier is not None and await session.get(ConnectorSyncRun, earlier) is None:
                earlier = None  # an imported job: nothing here was seen by that run
            decision, held = await self._review(session, run, earlier)
            notes = {**ctx.state.notes, _DECISION: decision}
            await lease.owned_update(
                session,
                run_id=ctx.run_id,
                owner=ctx.owner,
                values={
                    "checkpoint_cursor": finalize_checkpoint(ctx.state.cursor_after, notes),
                    "deletions_held": held,
                },
            )
        ctx.state.notes = notes
        if held:
            _logger.warning(
                "connector.sync.deletions_held",
                sync_run_id=str(ctx.run_id),
                organization_id=str(ctx.organization_id),
                provider_key=ctx.provider_key,
                items_missing=held,
                items_seen=ctx.state.items_seen,
            )

    async def _review(
        self, session: AsyncSession, run: ConnectorSyncRun, earlier: UUID | None
    ) -> tuple[dict, int]:
        """(what to remove, how many items stay although they are missing)"""
        differ = self.engine.differ
        live = await differ.count_live(session, run)
        missing = await differ.count_live(session, run, unseen=True)
        remove_all = {"remove": True, "also_unseen_by": None}
        if not _too_many(missing, live):
            return remove_all, 0
        if earlier is None:
            return {"remove": False, "also_unseen_by": None}, missing
        confirmed = await differ.count_live(session, run, unseen=True, also_unseen_by=earlier)
        rest = missing - confirmed
        if not _too_many(rest, live):
            return remove_all, 0
        return {"remove": confirmed > 0, "also_unseen_by": str(earlier)}, rest
