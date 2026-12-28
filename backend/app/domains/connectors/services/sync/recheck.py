"""Asks again who can open stored items, a limited number in each run.

Some sources change the readers of an item without reporting the item as changed. Between two
full passes an incremental run therefore reads the readers of
``CONNECTOR_ACCESS_CHECKS_PER_RUN`` stored items again, longest unchecked first, so that every
item gets its turn. Only for adapters with ``rechecks_access``.

``external_item_access.updated_at`` is the time an item was last checked or changed. An error
ends the checks of this run, not the run: the items stay first in line.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.access import beat
from app.domains.connectors.services.sync.context import RunContext, finalize_checkpoint
from app.domains.connectors.services.sync.pages import load_run
from app.domains.connectors.services.sync.scope import SyncScope

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_ITEMS_PER_CALL = 100
# When this run began with the checks, and how many it did.
_FROM = "checks_from"
_DONE = "checks_done"


class AccessRecheck:
    def __init__(self, engine: ConnectorSyncEngine) -> None:
        self.engine = engine

    async def run(self, scope: SyncScope, ctx: RunContext) -> None:
        # A full pass has just read every item.
        if not ctx.incremental or getattr(ctx.adapter, "rechecks_access", False) is not True:
            return
        begun = datetime.fromisoformat(
            str(ctx.state.notes.setdefault(_FROM, datetime.now(UTC).isoformat()))
        )
        while (
            left := settings.connector_access_checks_per_run - int(ctx.state.notes.get(_DONE, 0))
        ) > 0:
            ctx.check_budget()
            async with scope.transaction() as session:
                item_ids = await self.engine.access.repository.longest_unchecked(
                    session,
                    organization_id=ctx.organization_id,
                    connection_id=ctx.connection_id,
                    checked_before=begun,
                    limit=min(left, _ITEMS_PER_CALL),
                )
            if not item_ids:
                return
            try:
                found = await self._read(scope, ctx, item_ids)
            except Exception as exc:
                _logger.warning(
                    "connector.sync.access_checks_failed",
                    sync_run_id=str(ctx.run_id),
                    organization_id=str(ctx.organization_id),
                    connection_id=str(ctx.connection_id),
                    provider_key=ctx.provider_key,
                    error=exc.__class__.__name__,
                )
                return
            await self._save(scope, ctx, item_ids, found)

    async def _read(
        self, scope: SyncScope, ctx: RunContext, item_ids: Sequence[str]
    ) -> dict[str, ItemAccess]:
        async def call() -> dict[str, ItemAccess]:
            return await with_deadline(
                ctx.adapter.fetch_item_access(
                    provider_item_ids=item_ids, decrypted_credential=ctx.decrypted
                ),
                settings.connector_sync_call_timeout_seconds,
            )

        found: dict[str, ItemAccess] = await self.engine.fetcher.with_backoff(
            ctx, call, partial(beat, scope, ctx)
        )
        return found

    async def _save(
        self,
        scope: SyncScope,
        ctx: RunContext,
        asked: Sequence[str],
        found: dict[str, ItemAccess],
    ) -> None:
        now = datetime.now(UTC)
        notes = {**ctx.state.notes, _DONE: int(ctx.state.notes.get(_DONE, 0)) + len(asked)}
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            await self.engine.access.record_checked(
                session, run, asked=asked, found=found, narrowed=ctx.narrowed, now=now
            )
            await lease.owned_update(
                session,
                run_id=ctx.run_id,
                owner=ctx.owner,
                values={
                    **lease.progress_values(now),
                    "checkpoint_cursor": finalize_checkpoint(ctx.state.cursor_after, notes),
                },
            )
        ctx.state.notes = notes
        ctx.advance()
