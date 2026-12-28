"""Stores who can see synced items, page by page, and refreshes group members (C0a).

Access is written in the page transaction, also for items whose content did not change. An
item without reported access is stored as unknown, which is closed. Group members are read
from the provider at the end of a run, also of a failed one, with no transaction open. When
that fails the stored members stay and the run still succeeds: the access report shows how old
they are. The groups read longest ago come first, so a source that lets through only a part of
them at a time is read in full over several runs. They stay for ``CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS`` after the last read, then
the group is emptied: nobody keeps access through a group that can no longer
be checked.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import RunContext
from app.domains.connectors.services.sync.scope import SyncScope
from app.models.connector_access import ExternalItemAccess
from app.models.connector_sync import ConnectorSyncRun

if TYPE_CHECKING:
    from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

_logger = get_logger("connectors.sync_engine")
_GROUPS_PER_CALL = 20
_GROUPS_PER_STATEMENT = 500
# When this run began with the groups, and how many it asked for without an answer.
_GROUPS_FROM = "groups_from"
_GROUPS_UNREAD = "groups_unread"


async def beat(scope: SyncScope, ctx: RunContext) -> None:
    """Show that the run is alive while it waits for the source."""
    async with scope.transaction() as session:
        await lease.owned_update(
            session,
            run_id=ctx.run_id,
            owner=ctx.owner,
            values={"heartbeat_at": datetime.now(UTC)},
        )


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
        read_at: datetime | None = None,
    ) -> int:
        """Store the access of a page's items; returns how many changed. ``narrowed``: readers
        found with the text of an item, when they were fewer. ``read_at``: when the source was
        asked, see ``_store``."""
        reported = {item.provider_item_id: item.access or ItemAccess.unknown() for item in items}
        return await self._store(session, run, reported, narrowed, read_at)

    async def record_checked(
        self,
        session: AsyncSession,
        run: ConnectorSyncRun,
        *,
        asked: Sequence[str],
        found: Mapping[str, ItemAccess],
        narrowed: Mapping[str, ItemAccess],
        read_at: datetime,
        now: datetime,
    ) -> None:
        """Store the readers of items that were asked about again. Items without an answer keep
        theirs and also wait for their next turn, so that they do not hold up the others."""
        wanted = {item_id: found[item_id] for item_id in asked if item_id in found}
        await self._store(session, run, wanted, narrowed, read_at)
        scope = {"organization_id": run.organization_id, "connection_id": run.connection_id}
        ids = await self.repository.item_ids(session, **scope, provider_item_ids=asked)
        await self.repository.mark_checked(session, item_ids=ids.values(), now=now)

    async def _store(
        self,
        session: AsyncSession,
        run: ConnectorSyncRun,
        reported: dict[str, ItemAccess],
        narrowed: Mapping[str, ItemAccess],
        read_at: datetime | None,
    ) -> int:
        """When another sync job of the connection stored readers after ``read_at``, nobody knows
        which answer is newer: only the readers of both stay until the next check."""
        for provider_item_id in reported.keys() & narrowed.keys():
            access = reported[provider_item_id].narrowed_by(narrowed[provider_item_id])
            reported[provider_item_id] = access
        if not reported:
            return 0
        scope = {"organization_id": run.organization_id, "connection_id": run.connection_id}
        ids = await self.repository.item_ids(session, **scope, provider_item_ids=reported)
        later: set[UUID] = set()
        if read_at is not None:
            later = await self.repository.written_since(
                session, item_ids=ids.values(), since=read_at
            )
        existing = await self.repository.access_rows(session, item_ids=ids.values())
        for provider_item_id, item_id in ids.items():
            if item_id in later:
                stored = await self.repository.stored_access(session, existing[item_id])
                reported[provider_item_id] = reported[provider_item_id].narrowed_by(stored)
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
        # A run that continues in a new task leaves out what it read or could not read before.
        begun = str(ctx.state.notes.setdefault(_GROUPS_FROM, datetime.now(UTC).isoformat()))
        async with scope.transaction() as session:
            group_ids = await self.repository.group_ids(
                session,
                organization_id=ctx.organization_id,
                connection_id=ctx.connection_id,
                not_read_since=datetime.fromisoformat(begun),
            )
        group_ids = group_ids[int(ctx.state.notes.get(_GROUPS_UNREAD, 0)) :]
        for start in range(0, len(group_ids), _GROUPS_PER_CALL):
            ctx.check_budget()
            batch = group_ids[start : start + _GROUPS_PER_CALL]
            try:
                groups = await self._read_groups(scope, ctx, batch)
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

    async def _read_groups(
        self, scope: SyncScope, ctx: RunContext, batch: Sequence[str]
    ) -> list[GroupMembers]:
        """One batch; a short rate limit or outage is waited for."""

        async def call() -> list[GroupMembers]:
            return await with_deadline(
                ctx.adapter.fetch_group_members(
                    group_ids=batch, decrypted_credential=ctx.decrypted
                ),
                settings.connector_sync_call_timeout_seconds,
            )

        groups: list[GroupMembers] = await self.engine.fetcher.with_backoff(
            ctx, call, partial(beat, scope, ctx)
        )
        return groups

    async def expire_without_reading(self, session: AsyncSession, run: ConnectorSyncRun) -> None:
        """For a run that cannot begin, for example because the sign-in ended: members that
        nobody could read for too long end here too."""
        organization_id, connection_id = run.organization_id, run.connection_id
        group_ids = await self.repository.group_ids(
            session, organization_id=organization_id, connection_id=connection_id
        )
        max_age = timedelta(seconds=settings.connector_group_members_max_age_seconds)
        expired = 0
        for start in range(0, len(group_ids), _GROUPS_PER_STATEMENT):
            expired += await self.repository.expire_group_members(
                session,
                organization_id=organization_id,
                connection_id=connection_id,
                group_ids=group_ids[start : start + _GROUPS_PER_STATEMENT],
                read_before=datetime.now(UTC) - max_age,
            )
        if expired:
            _logger.warning(
                "connector.sync.group_members_expired",
                sync_run_id=str(run.id),
                organization_id=str(run.organization_id),
                connection_id=str(run.connection_id),
                groups=expired,
            )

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
        unread = len(set(asked) - {group.group_id for group in groups})
        notes = {
            **ctx.state.notes,
            _GROUPS_UNREAD: int(ctx.state.notes.get(_GROUPS_UNREAD, 0)) + unread,
        }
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
                    **ctx.finalize_values(notes),
                },
            )
        ctx.state.notes = notes
        ctx.advance()
