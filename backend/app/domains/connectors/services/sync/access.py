"""Stores who can see synced items, page by page, and refreshes group members (C0a).

Access is written in the page transaction, also for items whose content did not change. An
item without reported access is stored as unknown, which is closed. Group members are read
from the provider at the end of a run, also of a failed one, with no transaction open. When
that fails the stored members stay and the run still succeeds: the access report shows how old
they are. They stay for ``CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS`` after the last read, then
the group is emptied: nobody keeps access through a group that can no longer
be checked.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import RunContext, finalize_checkpoint
from app.domains.connectors.services.sync.scope import SyncScope
from app.models.connector_access import ExternalItemAccess
from app.models.connector_sync import ConnectorSyncRun

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_GROUPS_PER_CALL = 20
_GROUPS_PER_STATEMENT = 500
_GROUPS_DONE = "groups_done"


class SyncAccessWriter:
    def __init__(self, engine: ConnectorSyncEngine) -> None:
        self.engine = engine
        self.repository = ItemAccessRepository()

    async def record_page(
        self,
        session: AsyncSession,
        run: ConnectorSyncRun,
        items: Sequence[Any],
        narrowed: Mapping[str, ItemAccess],
    ) -> int:
        """Store the access of a page's items; returns how many changed. ``narrowed``: readers
        found with the text of an item, when they were fewer."""
        reported = {item.provider_item_id: item.access or ItemAccess.unknown() for item in items}
        for provider_item_id in reported.keys() & narrowed.keys():
            access = reported[provider_item_id].narrowed_by(narrowed[provider_item_id])
            reported[provider_item_id] = access
        if not reported:
            return 0
        scope = {"organization_id": run.organization_id, "connection_id": run.connection_id}
        ids = await self.repository.item_ids(session, **scope, provider_item_ids=reported)
        existing = await self.repository.access_rows(session, item_ids=ids.values())
        changed = {
            item_id: reported[provider_item_id]
            for provider_item_id, item_id in ids.items()
            if (row := existing.get(item_id)) is None
            or row.access_hash != reported[provider_item_id].digest()
        }
        await self._save(session, run, changed, existing)
        return len(changed)

    async def narrow_stored(
        self, session: AsyncSession, run: ConnectorSyncRun, item_id: UUID, found: ItemAccess
    ) -> None:
        """Keep only the stored readers of an item that ``found`` allows too."""
        existing = await self.repository.access_rows(session, item_ids=[item_id])
        stored = await self.repository.stored_access(session, existing.get(item_id))
        access = stored.narrowed_by(found)
        if access.digest() != stored.digest():
            await self._save(session, run, {item_id: access}, existing)

    async def _save(
        self,
        session: AsyncSession,
        run: ConnectorSyncRun,
        changed: Mapping[UUID, ItemAccess],
        existing: Mapping[UUID, ExternalItemAccess],
    ) -> None:
        if not changed:
            return
        scope = {"organization_id": run.organization_id, "connection_id": run.connection_id}
        principal_ids = await self.repository.save_principals(
            session,
            **scope,
            principals=[reader for access in changed.values() for reader in access.readers],
        )
        await self.repository.save_item_access(
            session, **scope, changed=changed, existing=existing, principal_ids=principal_ids
        )

    async def after_failure(self, scope: SyncScope, ctx: RunContext, *, signed_in: bool) -> None:
        """A run that failed for good still reads the group members, or lets old ones end."""
        if signed_in:
            try:
                return await self.refresh_groups(scope, ctx)
            except lease.LeaseLostError:
                raise
            except Exception as exc:
                _logger.warning(
                    "connector.sync.groups_after_failure",
                    sync_run_id=str(ctx.run_id),
                    organization_id=str(ctx.organization_id),
                    connection_id=str(ctx.connection_id),
                    provider_key=ctx.provider_key,
                    error=exc.__class__.__name__,
                )
        async with scope.transaction() as session:
            group_ids = await self.repository.group_ids(
                session, organization_id=ctx.organization_id, connection_id=ctx.connection_id
            )
        await self._expire_groups(scope, ctx, sorted(group_ids))

    async def refresh_groups(self, scope: SyncScope, ctx: RunContext) -> None:
        async with scope.transaction() as session:
            group_ids = await self.repository.group_ids(
                session, organization_id=ctx.organization_id, connection_id=ctx.connection_id
            )
        # A run that continues in a new task goes on after the last group it saved.
        done = str(ctx.state.notes.get(_GROUPS_DONE, ""))
        group_ids = sorted(group_id for group_id in group_ids if group_id > done)
        for start in range(0, len(group_ids), _GROUPS_PER_CALL):
            ctx.check_budget()
            batch = group_ids[start : start + _GROUPS_PER_CALL]
            try:
                groups = await with_deadline(
                    ctx.adapter.fetch_group_members(
                        group_ids=batch, decrypted_credential=ctx.decrypted
                    ),
                    settings.connector_sync_call_timeout_seconds,
                )
            except Exception as exc:
                _logger.warning(
                    "connector.sync.group_members_failed",
                    sync_run_id=str(ctx.run_id),
                    organization_id=str(ctx.organization_id),
                    connection_id=str(ctx.connection_id),
                    provider_key=ctx.provider_key,
                    groups_left=len(group_ids) - start,
                    error=exc.__class__.__name__,
                )
                await self._expire_groups(scope, ctx, group_ids[start:])
                return
            await self._save_groups(scope, ctx, batch, groups)
            await self._expire_groups(scope, ctx, batch)

    async def _expire_groups(
        self, scope: SyncScope, ctx: RunContext, group_ids: Sequence[str]
    ) -> None:
        max_age = timedelta(seconds=settings.connector_group_members_max_age_seconds)
        expired = 0
        for start in range(0, len(group_ids), _GROUPS_PER_STATEMENT):
            async with scope.transaction() as session:
                expired += await self.repository.expire_group_members(
                    session,
                    organization_id=ctx.organization_id,
                    connection_id=ctx.connection_id,
                    group_ids=group_ids[start : start + _GROUPS_PER_STATEMENT],
                    read_before=datetime.now(UTC) - max_age,
                )
        if expired:
            _logger.warning(
                "connector.sync.group_members_expired",
                sync_run_id=str(ctx.run_id),
                organization_id=str(ctx.organization_id),
                connection_id=str(ctx.connection_id),
                provider_key=ctx.provider_key,
                groups=expired,
            )

    async def _save_groups(
        self, scope: SyncScope, ctx: RunContext, asked: Sequence[str], groups: list[GroupMembers]
    ) -> None:
        now = datetime.now(UTC)
        notes = {**ctx.state.notes, _GROUPS_DONE: asked[-1]}
        async with scope.transaction() as session:
            for group in groups:
                if group.group_id not in asked:
                    continue
                await self.repository.save_group_members(
                    session,
                    organization_id=ctx.organization_id,
                    connection_id=ctx.connection_id,
                    group_id=group.group_id,
                    members=group.members,
                    now=now,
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
