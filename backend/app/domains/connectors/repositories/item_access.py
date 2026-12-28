"""Storage of source access: people, groups, item modes, and readers (C0a)."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    AccessPrincipalKind,
    ItemAccess,
    ItemAccessMode,
)
from app.models.connector import ExternalItem
from app.models.connector_access import (
    ExternalGroupMember,
    ExternalItemAccess,
    ExternalItemReader,
    ExternalPrincipal,
)
from app.models.enums import ExternalItemType

_BATCH = 1000
PrincipalKey = tuple[str, str]


def principal_key(principal: AccessPrincipal) -> PrincipalKey:
    return principal.kind.value, principal.provider_id


def _batches[T](values: Sequence[T]) -> Iterable[Sequence[T]]:
    for start in range(0, len(values), _BATCH):
        yield values[start : start + _BATCH]


async def _insert_missing(session: AsyncSession, model: Any, rows: list[dict[str, Any]]) -> None:
    """Insert rows, leaving out those another sync of the connection wrote meanwhile."""
    sqlite = session.get_bind().dialect.name == "sqlite"
    insert: Any = sqlite_insert if sqlite else postgresql_insert
    for batch in _batches(rows):
        await session.execute(insert(model).values(list(batch)).on_conflict_do_nothing())


class ItemAccessRepository:
    async def item_ids(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        provider_item_ids: Collection[str],
    ) -> dict[str, UUID]:
        rows = await session.execute(
            select(ExternalItem.provider_item_id, ExternalItem.id).where(
                ExternalItem.organization_id == organization_id,
                ExternalItem.connection_id == connection_id,
                ExternalItem.provider_item_id.in_(provider_item_ids),
            )
        )
        return {provider_item_id: item_id for provider_item_id, item_id in rows}

    async def access_rows(
        self, session: AsyncSession, *, item_ids: Collection[UUID]
    ) -> dict[UUID, ExternalItemAccess]:
        rows = await session.execute(
            select(ExternalItemAccess).where(ExternalItemAccess.external_item_id.in_(item_ids))
        )
        return {row.external_item_id: row for row in rows.scalars()}

    async def written_since(
        self, session: AsyncSession, *, item_ids: Collection[UUID], since: datetime
    ) -> set[UUID]:
        """Items whose access was checked or changed after ``since``. All given rows are locked
        until the transaction ends, so that two sync jobs do not write at the same time."""
        rows = await session.execute(
            select(ExternalItemAccess.external_item_id, ExternalItemAccess.updated_at > since)
            .where(ExternalItemAccess.external_item_id.in_(item_ids))
            .order_by(ExternalItemAccess.external_item_id)
            .with_for_update()
        )
        return {item_id for item_id, is_later in rows if is_later}

    async def stored_access(
        self, session: AsyncSession, row: ExternalItemAccess | None
    ) -> ItemAccess:
        """The access of one item as it is stored; unknown when there is none."""
        if row is None:
            return ItemAccess.unknown()
        readers = await session.execute(
            select(ExternalPrincipal)
            .join(ExternalItemReader, ExternalItemReader.principal_id == ExternalPrincipal.id)
            .where(ExternalItemReader.external_item_id == row.external_item_id)
        )
        return ItemAccess(
            mode=ItemAccessMode(row.mode),
            readers=tuple(
                AccessPrincipal(
                    kind=AccessPrincipalKind(reader.kind),
                    provider_id=reader.provider_id,
                    email=reader.email,
                )
                for reader in readers.scalars()
            ),
        )

    async def close_connection(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID
    ) -> None:
        """Forget who could read the items of a connection; a full pass stores it again.

        The items become unknown, which is closed, so the next sync sees a difference.
        """
        mine = {"organization_id": organization_id, "connection_id": connection_id}
        people = select(ExternalPrincipal.id).filter_by(**mine)
        for model, column in (
            (ExternalItemReader, ExternalItemReader.principal_id),
            (ExternalGroupMember, ExternalGroupMember.group_id),
        ):
            await session.execute(
                delete(model).where(column.in_(people)).execution_options(synchronize_session=False)
            )
        await session.execute(
            delete(ExternalPrincipal).filter_by(**mine).execution_options(synchronize_session=False)
        )
        closed = ItemAccess.unknown()
        await session.execute(
            update(ExternalItemAccess)
            .filter_by(**mine)
            .values(mode=closed.mode.value, access_hash=closed.digest())
            .execution_options(synchronize_session=False)
        )

    async def save_principals(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        principals: Iterable[AccessPrincipal],
    ) -> dict[PrincipalKey, UUID]:
        """Row ids by key; new ones are added and changed addresses updated.

        A missing address keeps the stored one (some answers leave it out), unless the source
        says that it ended (``email_ended``). An address belongs
        to one person per connection: when it moves to somebody else, the previous holder
        loses it, so a reused address does not open the old person's items.
        """
        wanted: dict[PrincipalKey, AccessPrincipal] = {}
        for principal in principals:
            key = principal_key(principal)
            if key not in wanted or wanted[key].email is None:
                wanted[key] = principal
        if not wanted:
            return {}
        stored = await self._load(session, connection_id, wanted)
        await _insert_missing(
            session,
            ExternalPrincipal,
            [
                {
                    "id": uuid4(),
                    "organization_id": organization_id,
                    "connection_id": connection_id,
                    "kind": key[0],
                    "provider_id": key[1],
                }
                for key in sorted(wanted)
                if key not in stored
            ],
        )
        if len(stored) < len(wanted):
            stored = await self._load(session, connection_id, wanted)
        moved = {
            principal.email: stored[key][0]
            for key, principal in sorted(wanted.items())
            if principal.email is not None and stored[key][1] != principal.email
        }
        ended = [
            stored[key][0]
            for key, principal in wanted.items()
            if principal.email_ended and stored[key][1] is not None
        ]
        for ids in _batches(sorted(ended)):
            await session.execute(
                update(ExternalPrincipal)
                .where(ExternalPrincipal.id.in_(ids))
                .values(email=None)
                .execution_options(synchronize_session=False)
            )
        for batch in _batches(sorted(moved)):
            await session.execute(
                update(ExternalPrincipal)
                .where(
                    ExternalPrincipal.connection_id == connection_id,
                    ExternalPrincipal.email.in_(batch),
                )
                .values(email=None)
                .execution_options(synchronize_session=False)
            )
        for email, principal_id in moved.items():
            await session.execute(
                update(ExternalPrincipal)
                .where(ExternalPrincipal.id == principal_id)
                .values(email=email)
                .execution_options(synchronize_session=False)
            )
        return {key: row[0] for key, row in stored.items()}

    async def _load(
        self, session: AsyncSession, connection_id: UUID, wanted: Collection[PrincipalKey]
    ) -> dict[PrincipalKey, tuple[UUID, str | None]]:
        found: dict[PrincipalKey, tuple[UUID, str | None]] = {}
        for kind in AccessPrincipalKind:
            ids = sorted(provider_id for key, provider_id in wanted if key == kind.value)
            for batch in _batches(ids):
                rows = await session.execute(
                    select(
                        ExternalPrincipal.provider_id,
                        ExternalPrincipal.id,
                        ExternalPrincipal.email,
                    ).where(
                        ExternalPrincipal.connection_id == connection_id,
                        ExternalPrincipal.kind == kind.value,
                        ExternalPrincipal.provider_id.in_(batch),
                    )
                )
                for provider_id, row_id, email in rows:
                    found[(kind.value, provider_id)] = (row_id, email)
        return found

    async def save_item_access(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        changed: Mapping[UUID, ItemAccess],
        existing: Mapping[UUID, ExternalItemAccess],
        principal_ids: Mapping[PrincipalKey, UUID],
    ) -> None:
        """Replace the mode and the readers of the changed items."""
        await session.execute(
            delete(ExternalItemReader)
            .where(ExternalItemReader.external_item_id.in_(changed))
            .execution_options(synchronize_session=False)
        )
        added: list[dict[str, Any]] = []
        readers: list[dict[str, Any]] = []
        for item_id, access in changed.items():
            row = existing.get(item_id)
            if row is None:
                added.append(
                    {
                        "id": uuid4(),
                        "organization_id": organization_id,
                        "connection_id": connection_id,
                        "external_item_id": item_id,
                        "mode": access.mode.value,
                        "access_hash": access.digest(),
                    }
                )
            else:
                row.mode, row.access_hash = access.mode.value, access.digest()
                # Not the start of the transaction, which can be minutes ago.
                row.updated_at = datetime.now(UTC)
            readers.extend(
                {
                    "id": uuid4(),
                    "organization_id": organization_id,
                    "external_item_id": item_id,
                    "principal_id": principal_ids[principal_key(reader)],
                }
                for reader in access.readers
            )
        await _insert_missing(session, ExternalItemAccess, added)
        await _insert_missing(session, ExternalItemReader, readers)
        await session.flush()

    async def longest_unchecked(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        checked_before: datetime,
        limit: int,
    ) -> list[str]:
        """Provider ids of live items, those whose readers were checked longest ago first. A
        folder has no content to find, so it is left out."""
        rows = await session.execute(
            select(ExternalItem.provider_item_id)
            .join(ExternalItemAccess, ExternalItemAccess.external_item_id == ExternalItem.id)
            .where(
                ExternalItemAccess.organization_id == organization_id,
                ExternalItemAccess.connection_id == connection_id,
                ExternalItemAccess.updated_at < checked_before,
                ExternalItem.deleted_at.is_(None),
                ExternalItem.item_type != ExternalItemType.folder.value,
            )
            .order_by(ExternalItemAccess.updated_at, ExternalItemAccess.id)
            .limit(limit)
        )
        return list(rows.scalars())

    async def mark_checked(
        self, session: AsyncSession, *, item_ids: Collection[UUID], now: datetime
    ) -> None:
        await session.execute(
            update(ExternalItemAccess)
            .where(ExternalItemAccess.external_item_id.in_(item_ids))
            .values(updated_at=now)
            .execution_options(synchronize_session=False)
        )

    async def group_ids(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        not_read_since: datetime | None = None,
    ) -> list[str]:
        """Provider ids of the groups that give access to at least one item: never read ones
        first, then those read longest ago. ``not_read_since`` leaves out the others."""
        read_at = ExternalPrincipal.members_synced_at
        waiting = (
            [] if not_read_since is None else [or_(read_at.is_(None), read_at < not_read_since)]
        )
        used = select(ExternalItemReader.principal_id).where(
            ExternalItemReader.principal_id == ExternalPrincipal.id
        )
        rows = await session.execute(
            select(ExternalPrincipal.provider_id)
            .where(
                ExternalPrincipal.organization_id == organization_id,
                ExternalPrincipal.connection_id == connection_id,
                ExternalPrincipal.kind == AccessPrincipalKind.group.value,
                used.exists(),
                *waiting,
            )
            .order_by(read_at.is_not(None), read_at, ExternalPrincipal.provider_id)
        )
        return list(rows.scalars())

    async def save_group_members(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        group_id: str,
        members: Collection[AccessPrincipal],
        now: datetime,
    ) -> None:
        """Make ``members`` the people of the group: remove who left, add who joined."""
        ids = await self.save_principals(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
            principals=[AccessPrincipal.group(group_id), *members],
        )
        group = ids.pop((AccessPrincipalKind.group.value, group_id))
        current = set(
            (
                await session.execute(
                    select(ExternalGroupMember.member_id).where(
                        ExternalGroupMember.group_id == group
                    )
                )
            ).scalars()
        )
        wanted = set(ids.values())
        for batch in _batches(sorted(current - wanted)):
            await session.execute(
                delete(ExternalGroupMember)
                .where(
                    ExternalGroupMember.group_id == group,
                    ExternalGroupMember.member_id.in_(batch),
                )
                .execution_options(synchronize_session=False)
            )
        await _insert_missing(
            session,
            ExternalGroupMember,
            [
                {
                    "id": uuid4(),
                    "organization_id": organization_id,
                    "group_id": group,
                    "member_id": member_id,
                }
                for member_id in sorted(wanted - current)
            ],
        )
        await session.execute(
            update(ExternalPrincipal)
            .where(ExternalPrincipal.id == group)
            .values(members_synced_at=now)
            .execution_options(synchronize_session=False)
        )

    async def expire_group_members(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        group_ids: Collection[str],
        read_before: datetime,
    ) -> int:
        """Empty the groups last read before ``read_before``; returns how many there were."""
        stale = list(
            (
                await session.execute(
                    select(ExternalPrincipal.id).where(
                        ExternalPrincipal.organization_id == organization_id,
                        ExternalPrincipal.connection_id == connection_id,
                        ExternalPrincipal.kind == AccessPrincipalKind.group.value,
                        ExternalPrincipal.provider_id.in_(group_ids),
                        ExternalPrincipal.members_synced_at < read_before,
                    )
                )
            ).scalars()
        )
        if stale:
            await session.execute(
                delete(ExternalGroupMember)
                .where(ExternalGroupMember.group_id.in_(stale))
                .execution_options(synchronize_session=False)
            )
            # Never read: the group grants nothing, and the access report counts it.
            await session.execute(
                update(ExternalPrincipal)
                .where(ExternalPrincipal.id.in_(stale))
                .values(members_synced_at=None)
                .execution_options(synchronize_session=False)
            )
        return len(stale)
