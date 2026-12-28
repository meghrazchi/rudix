"""Persistence of scope labels and their assignments. Every query is organization-scoped."""

from __future__ import annotations

from collections.abc import Collection as AbstractCollection
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collection import Collection
from app.models.connector import ExternalSource
from app.models.data_scope import DataScopeAssignment, DataScopeLabel, DataScopeMetadataRule
from app.models.metadata import MetadataField
from app.shared.pagination import CursorValue, apply_keyset

LABEL_SORT = "ai_security.data_scopes"


class DataScopeRepository:
    async def count(self, session: AsyncSession, *, organization_id: UUID) -> int:
        stmt = select(func.count(DataScopeLabel.id)).where(
            DataScopeLabel.organization_id == organization_id
        )
        return int(await session.scalar(stmt) or 0)

    async def get(
        self, session: AsyncSession, *, organization_id: UUID, label_id: UUID, lock: bool = False
    ) -> DataScopeLabel | None:
        stmt = select(DataScopeLabel).where(
            DataScopeLabel.id == label_id, DataScopeLabel.organization_id == organization_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await session.execute(stmt)).scalar_one_or_none()

    async def list_page(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        scope_type: str | None,
        keyset: list[CursorValue] | None,
        limit: int,
    ) -> list[DataScopeLabel]:
        stmt = select(DataScopeLabel).where(DataScopeLabel.organization_id == organization_id)
        if scope_type is not None:
            stmt = stmt.where(DataScopeLabel.scope_type == scope_type)
        if keyset is not None:
            stmt = apply_keyset(stmt, (DataScopeLabel.created_at, DataScopeLabel.id), True, keyset)
        stmt = stmt.order_by(DataScopeLabel.created_at.desc(), DataScopeLabel.id.desc())
        return list((await session.execute(stmt.limit(limit))).scalars().all())

    async def existing_label_ids(
        self, session: AsyncSession, *, organization_id: UUID, label_ids: AbstractCollection[UUID]
    ) -> set[UUID]:
        if not label_ids:
            return set()
        stmt = select(DataScopeLabel.id).where(
            DataScopeLabel.organization_id == organization_id, DataScopeLabel.id.in_(label_ids)
        )
        return set((await session.execute(stmt)).scalars().all())

    async def existing_source_ids(
        self, session: AsyncSession, *, organization_id: UUID, source_ids: AbstractCollection[UUID]
    ) -> set[UUID]:
        if not source_ids:
            return set()
        stmt = select(ExternalSource.id).where(
            ExternalSource.organization_id == organization_id, ExternalSource.id.in_(source_ids)
        )
        return set((await session.execute(stmt)).scalars().all())

    async def existing_field_ids(
        self, session: AsyncSession, *, organization_id: UUID, field_ids: AbstractCollection[UUID]
    ) -> set[UUID]:
        if not field_ids:
            return set()
        stmt = select(MetadataField.id).where(
            MetadataField.organization_id == organization_id, MetadataField.id.in_(field_ids)
        )
        return set((await session.execute(stmt)).scalars().all())

    async def collection_exists(
        self, session: AsyncSession, *, organization_id: UUID, collection_id: UUID
    ) -> bool:
        stmt = select(Collection.id).where(
            Collection.id == collection_id, Collection.organization_id == organization_id
        )
        return await session.scalar(stmt) is not None

    async def labels_of_collection(
        self, session: AsyncSession, *, organization_id: UUID, collection_id: UUID
    ) -> list[DataScopeLabel]:
        stmt = (
            select(DataScopeLabel)
            .join(DataScopeAssignment, DataScopeAssignment.label_id == DataScopeLabel.id)
            .where(
                DataScopeAssignment.organization_id == organization_id,
                DataScopeAssignment.collection_id == collection_id,
                DataScopeLabel.organization_id == organization_id,
            )
            .order_by(DataScopeLabel.scope_type, DataScopeLabel.scope_value)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def replace_collection_labels(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        collection_id: UUID,
        label_ids: AbstractCollection[UUID],
        user_id: UUID | None,
    ) -> None:
        owned = (
            DataScopeAssignment.organization_id == organization_id,
            DataScopeAssignment.collection_id == collection_id,
        )
        current = set(
            (await session.execute(select(DataScopeAssignment.label_id).where(*owned))).scalars()
        )
        removed = current - set(label_ids)
        if removed:
            await session.execute(
                delete(DataScopeAssignment).where(*owned, DataScopeAssignment.label_id.in_(removed))
            )
        session.add_all(
            DataScopeAssignment(
                organization_id=organization_id,
                label_id=label_id,
                collection_id=collection_id,
                created_by_id=user_id,
            )
            for label_id in sorted(set(label_ids) - current)
        )
        await session.flush()

    async def source_ids(
        self, session: AsyncSession, *, organization_id: UUID, label_id: UUID
    ) -> list[UUID]:
        stmt = select(DataScopeAssignment.external_source_id).where(
            DataScopeAssignment.organization_id == organization_id,
            DataScopeAssignment.label_id == label_id,
            DataScopeAssignment.external_source_id.is_not(None),
        )
        return sorted(item for item in (await session.execute(stmt)).scalars() if item is not None)

    async def collection_count(
        self, session: AsyncSession, *, organization_id: UUID, label_id: UUID
    ) -> int:
        stmt = select(func.count(DataScopeAssignment.id)).where(
            DataScopeAssignment.organization_id == organization_id,
            DataScopeAssignment.label_id == label_id,
            DataScopeAssignment.collection_id.is_not(None),
        )
        return int(await session.scalar(stmt) or 0)

    async def replace_sources(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        label_id: UUID,
        source_ids: AbstractCollection[UUID],
        user_id: UUID | None,
    ) -> None:
        current = set(
            await self.source_ids(session, organization_id=organization_id, label_id=label_id)
        )
        removed = current - set(source_ids)
        if removed:
            await session.execute(
                delete(DataScopeAssignment).where(
                    DataScopeAssignment.organization_id == organization_id,
                    DataScopeAssignment.label_id == label_id,
                    DataScopeAssignment.external_source_id.in_(removed),
                )
            )
        session.add_all(
            DataScopeAssignment(
                organization_id=organization_id,
                label_id=label_id,
                external_source_id=source_id,
                created_by_id=user_id,
            )
            for source_id in sorted(set(source_ids) - current)
        )
        await session.flush()

    async def rules(
        self, session: AsyncSession, *, organization_id: UUID, label_id: UUID
    ) -> list[DataScopeMetadataRule]:
        stmt = (
            select(DataScopeMetadataRule)
            .where(
                DataScopeMetadataRule.organization_id == organization_id,
                DataScopeMetadataRule.label_id == label_id,
            )
            .order_by(DataScopeMetadataRule.field_id, DataScopeMetadataRule.match_value)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def replace_rules(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        label_id: UUID,
        rules: Sequence[tuple[UUID, str]],
    ) -> None:
        await session.execute(
            delete(DataScopeMetadataRule).where(
                DataScopeMetadataRule.organization_id == organization_id,
                DataScopeMetadataRule.label_id == label_id,
            )
        )
        session.add_all(
            DataScopeMetadataRule(
                organization_id=organization_id,
                label_id=label_id,
                field_id=field_id,
                match_value=match_value,
            )
            for field_id, match_value in dict.fromkeys(rules)
        )
        await session.flush()
