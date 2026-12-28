"""Asks about missing items by id, for providers whose listing may leave out what still exists.

A search is not an inventory: an item it did not return may be there all the same. Such an
adapter sets ``listing_may_omit``, and after a full pass every missing item is read by id. Only
what is really gone is removed; the rest counts as seen by this run. One run asks about items
until ``CONNECTOR_SYNC_MISSING_CHECKS_PER_RUN`` of them turned out to be still there, those that
were not looked at for the longest time first. What is gone does not count, so the many items of
a deleted table leave in one run. What is left stays as it is until the next full pass.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.provider_adapter import MissingItem
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import RunContext, finalize_checkpoint
from app.domains.connectors.services.sync.pages import SyncPager, is_cancelled_now, load_run
from app.domains.connectors.services.sync.scope import SyncScope

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_ITEMS_PER_CALL = 20
_CHECKED = "missing_checked"


class MissingItems:
    def __init__(self, engine: ConnectorSyncEngine, pager: SyncPager) -> None:
        self.engine = engine
        self.pager = pager

    async def run(self, scope: SyncScope, ctx: RunContext, earlier: UUID | None) -> bool:
        """Remove the missing items that are gone; False when the run was cancelled."""
        limit = settings.connector_sync_missing_checks_per_run
        # A run that continues in a new task does not start to count again.
        while (left := limit - int(ctx.state.notes.get(_CHECKED, 0))) > 0:
            if await is_cancelled_now(scope, ctx):
                return False
            ctx.check_budget()
            async with scope.transaction() as session:
                run = await load_run(session, ctx)
                asked = await self.engine.differ.unseen_items(
                    session, run, limit=min(_ITEMS_PER_CALL, left), also_unseen_by=earlier
                )
            if not asked:
                return True
            gone = await self._ask(scope, ctx, asked)
            await self._store(scope, ctx, asked, gone)
        await self._report_rest(scope, ctx, earlier)
        return True

    async def _ask(
        self, scope: SyncScope, ctx: RunContext, asked: Sequence[MissingItem]
    ) -> set[str]:
        """Which of them are gone; no transaction is open."""

        async def call() -> set[str]:
            return await with_deadline(
                ctx.adapter.find_gone(
                    items=asked,
                    provider_source_id=ctx.provider_source_id,
                    decrypted_credential=ctx.decrypted,
                ),
                settings.connector_sync_call_timeout_seconds,
            )

        found: set[str] = await self.pager.call_provider(scope, ctx, call)
        return found.intersection(item.provider_item_id for item in asked)

    async def _store(
        self, scope: SyncScope, ctx: RunContext, asked: Sequence[MissingItem], gone: set[str]
    ) -> None:
        differ = self.engine.differ
        there = [item.provider_item_id for item in asked if item.provider_item_id not in gone]
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            removed = await differ.tombstone_gone(session, run=run, provider_item_ids=gone)
            await differ.mark_seen(session, run, there)
            still_there = int(ctx.state.notes.get(_CHECKED, 0)) + len(there)
            notes = {**ctx.state.notes, _CHECKED: still_there}
            deleted = ctx.state.items_deleted + removed
            await lease.owned_update(
                session,
                run_id=ctx.run_id,
                owner=ctx.owner,
                values={
                    **lease.progress_values(datetime.now(UTC)),
                    "items_deleted": deleted,
                    "checkpoint_cursor": finalize_checkpoint(ctx.state.cursor_after, notes),
                },
            )
        ctx.state.notes = notes
        ctx.state.items_deleted = deleted
        ctx.advance()

    async def _report_rest(self, scope: SyncScope, ctx: RunContext, earlier: UUID | None) -> None:
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            left = await self.engine.differ.count_live(
                session, run, unseen=True, also_unseen_by=earlier
            )
        if left:
            _logger.info(
                "connector.sync.missing_items_left",
                sync_run_id=str(ctx.run_id),
                organization_id=str(ctx.organization_id),
                provider_key=ctx.provider_key,
                items_left=left,
            )
