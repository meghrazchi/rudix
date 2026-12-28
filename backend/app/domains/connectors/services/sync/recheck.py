"""Asks again who can open stored items, a limited number in each run.

Some sources change the readers of an item without reporting the item as changed. Between two
full passes an incremental run therefore reads the readers of
``CONNECTOR_ACCESS_CHECKS_PER_RUN`` stored items again, longest unchecked first, so that every
item gets its turn. Only for adapters with ``rechecks_access``.

``external_item_access.updated_at`` is the time an item was last checked or changed. An error
ends the checks of this run, not the run. After a limit or a refused sign-in the items stay first in
line. After any other error they are asked for one by one, then in growing parts: the one that
breaks the call goes to the end of the line and does not hold up the others.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.provider_adapter import ConnectorAuthError
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.access import beat
from app.domains.connectors.services.sync.context import RunContext
from app.domains.connectors.services.sync.fetcher import RateLimitDeferred
from app.domains.connectors.services.sync.pages import load_run, rechecks_access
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
        if ctx.incremental:
            await self._check(scope, ctx)

    async def after_failure(self, scope: SyncScope, ctx: RunContext) -> None:
        """A run that failed for good still checks: a listing that does not work must not keep
        a lost right alive."""
        try:
            await self._check(scope, ctx)
        except (lease.LeaseLostError, SoftTimeLimitExceeded):
            raise
        except Exception as exc:
            self._log_failure(ctx, exc)

    async def _check(self, scope: SyncScope, ctx: RunContext) -> None:
        if not rechecks_access(ctx.adapter):
            return
        begun = datetime.fromisoformat(
            str(ctx.state.notes.setdefault(_FROM, datetime.now(UTC).isoformat()))
        )
        size = _ITEMS_PER_CALL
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
                    limit=min(left, size),
                )
            if not item_ids:
                return
            read_at = datetime.now(UTC)
            try:
                found = await self._read(scope, ctx, item_ids)
            except (lease.LeaseLostError, SoftTimeLimitExceeded):
                raise
            except Exception as exc:
                self._log_failure(ctx, exc)
                if isinstance(exc, RateLimitDeferred | ConnectorAuthError):
                    return
                if len(item_ids) > 1:
                    size = 1
                    continue
                # This one waits for its next turn, or it would keep all others from theirs.
                await self._save(scope, ctx, item_ids, {}, read_at)
                return
            await self._save(scope, ctx, item_ids, found, read_at)
            size = min(size * 4, _ITEMS_PER_CALL)

    @staticmethod
    def _log_failure(ctx: RunContext, exc: Exception) -> None:
        _logger.warning(
            "connector.sync.access_checks_failed",
            sync_run_id=str(ctx.run_id),
            organization_id=str(ctx.organization_id),
            connection_id=str(ctx.connection_id),
            provider_key=ctx.provider_key,
            error=exc.__class__.__name__,
        )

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
        read_at: datetime,
    ) -> None:
        now = datetime.now(UTC)
        notes = {**ctx.state.notes, _DONE: int(ctx.state.notes.get(_DONE, 0)) + len(asked)}
        async with scope.transaction() as session:
            run = await load_run(session, ctx)
            await self.engine.access.record_checked(
                session,
                run,
                asked=asked,
                found=found,
                narrowed=ctx.narrowed,
                read_at=read_at,
                now=now,
            )
            await lease.owned_update(
                session,
                run_id=ctx.run_id,
                owner=ctx.owner,
                values={
                    **lease.progress_values(now),
                    **ctx.finalize_values(notes),
                },
            )
        ctx.state.notes = notes
        ctx.advance()
