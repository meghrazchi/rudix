"""Scope label administration (R19-01). Callers commit; audit rows join the same transaction."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_security.errors import AiSecurityError, ConflictError, NotFoundError
from app.domains.ai_security.repositories.data_scopes import LABEL_SORT, DataScopeRepository
from app.domains.ai_security.schemas.data_scopes import (
    CollectionScopeLabelsResponse,
    DataScopeCreateRequest,
    DataScopeDetailResponse,
    DataScopeListResponse,
    DataScopeResponse,
    DataScopeUpdateRequest,
    MetadataRule,
)
from app.models.data_scope import DataScopeLabel
from app.shared.pagination import encode_cursor, resolve_page_request, split_page, typed_keyset

_RESOURCE = "data_scope_label"


def label_response(label: DataScopeLabel) -> DataScopeResponse:
    return DataScopeResponse(
        id=label.id,
        scope_type=label.scope_type,
        scope_value=label.scope_value,
        display_name=label.display_name,
        is_active=label.is_active,
        created_at=label.created_at,
        updated_at=label.updated_at,
    )


class DataScopeService:
    def __init__(
        self,
        repository: DataScopeRepository | None = None,
        audit: AuditLogService | None = None,
    ) -> None:
        self._repository = repository or DataScopeRepository()
        self._audit = audit or AuditLogService()

    async def list_labels(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        scope_type: str | None,
        cursor: str | None,
        limit: int,
    ) -> DataScopeListResponse:
        page = resolve_page_request(
            cursor=cursor, offset=0, include_total=False, sort_name=LABEL_SORT
        )
        rows = await self._repository.list_page(
            session,
            organization_id=organization_id,
            scope_type=scope_type,
            keyset=typed_keyset(page, datetime, UUID),
            limit=limit + 1,
        )
        items, more = split_page(rows, limit)
        last = items[-1] if more else None
        return DataScopeListResponse(
            items=[label_response(item) for item in items],
            next_cursor=encode_cursor(LABEL_SORT, [last.created_at, last.id]) if last else None,
        )

    async def get_label(
        self, session: AsyncSession, *, organization_id: UUID, label_id: UUID
    ) -> DataScopeDetailResponse:
        label = await self._repository.get(
            session, organization_id=organization_id, label_id=label_id
        )
        if label is None:
            raise NotFoundError("data_scope_not_found", "Scope label not found")
        return await self._detail(session, label)

    async def create_label(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        payload: DataScopeCreateRequest,
        request_id: str | None,
    ) -> DataScopeDetailResponse:
        count = await self._repository.count(session, organization_id=organization_id)
        if count >= settings.ai_security_max_scope_labels:
            raise ConflictError("data_scope_limit", "The scope label limit is reached")
        await self._check_targets(
            session,
            organization_id=organization_id,
            source_ids=payload.external_source_ids,
            rules=payload.metadata_rules,
        )
        label = DataScopeLabel(
            organization_id=organization_id,
            scope_type=payload.scope_type,
            scope_value=payload.scope_value,
            display_name=payload.display_name,
            created_by_id=user_id,
        )
        try:
            async with session.begin_nested():
                session.add(label)
        except IntegrityError as exc:
            raise ConflictError(
                "data_scope_exists", "A label with this type and value already exists"
            ) from exc
        await self._replace_targets(
            session, label, payload.external_source_ids, payload.metadata_rules, user_id
        )
        await self._record(session, label, user_id, "created", request_id)
        return await self._detail(session, label)

    async def update_label(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        label_id: UUID,
        payload: DataScopeUpdateRequest,
        request_id: str | None,
    ) -> DataScopeDetailResponse:
        label = await self._repository.get(
            session, organization_id=organization_id, label_id=label_id, lock=True
        )
        if label is None:
            raise NotFoundError("data_scope_not_found", "Scope label not found")
        await self._check_targets(
            session,
            organization_id=organization_id,
            source_ids=payload.external_source_ids or [],
            rules=payload.metadata_rules or [],
        )
        label.display_name = payload.display_name
        label.is_active = payload.is_active
        await self._replace_targets(
            session, label, payload.external_source_ids, payload.metadata_rules, user_id
        )
        await self._record(session, label, user_id, "updated", request_id)
        await session.refresh(label)
        return await self._detail(session, label)

    async def get_collection_labels(
        self, session: AsyncSession, *, organization_id: UUID, collection_id: UUID
    ) -> CollectionScopeLabelsResponse:
        await self._require_collection(session, organization_id, collection_id)
        labels = await self._repository.labels_of_collection(
            session, organization_id=organization_id, collection_id=collection_id
        )
        return CollectionScopeLabelsResponse(
            collection_id=collection_id, labels=[label_response(item) for item in labels]
        )

    async def set_collection_labels(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        collection_id: UUID,
        label_ids: Sequence[UUID],
        request_id: str | None,
    ) -> CollectionScopeLabelsResponse:
        await self._require_collection(session, organization_id, collection_id)
        wanted = set(label_ids)
        if len(wanted) > settings.ai_security_max_labels_per_target:
            raise AiSecurityError("too_many_labels", "Too many scope labels on one collection")
        known = await self._repository.existing_label_ids(
            session, organization_id=organization_id, label_ids=wanted
        )
        if wanted - known:
            raise AiSecurityError("unknown_label", "One or more scope labels were not found")
        try:
            async with session.begin_nested():
                await self._repository.replace_collection_labels(
                    session,
                    organization_id=organization_id,
                    collection_id=collection_id,
                    label_ids=wanted,
                    user_id=user_id,
                )
        except IntegrityError as exc:
            raise ConflictError(
                "scope_labels_changed", "The labels changed at the same time; try again"
            ) from exc
        await self._audit.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action="ai_security.collection_scope_labels.updated",
            resource_type="collection",
            resource_id=collection_id,
            request_id=request_id,
            metadata={"label_count": len(wanted)},
        )
        return await self.get_collection_labels(
            session, organization_id=organization_id, collection_id=collection_id
        )

    async def _require_collection(
        self, session: AsyncSession, organization_id: UUID, collection_id: UUID
    ) -> None:
        if not await self._repository.collection_exists(
            session, organization_id=organization_id, collection_id=collection_id
        ):
            raise NotFoundError("collection_not_found", "Collection not found")

    async def _check_targets(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        source_ids: Sequence[UUID],
        rules: Sequence[MetadataRule],
    ) -> None:
        sources = set(source_ids)
        known_sources = await self._repository.existing_source_ids(
            session, organization_id=organization_id, source_ids=sources
        )
        if sources - known_sources:
            raise AiSecurityError("unknown_source", "One or more connector sources were not found")
        fields = {rule.field_id for rule in rules}
        known_fields = await self._repository.existing_field_ids(
            session, organization_id=organization_id, field_ids=fields
        )
        if fields - known_fields:
            raise AiSecurityError("unknown_field", "One or more metadata fields were not found")

    async def _replace_targets(
        self,
        session: AsyncSession,
        label: DataScopeLabel,
        source_ids: Sequence[UUID] | None,
        rules: Sequence[MetadataRule] | None,
        user_id: UUID | None,
    ) -> None:
        if source_ids is not None:
            await self._repository.replace_sources(
                session,
                organization_id=label.organization_id,
                label_id=label.id,
                source_ids=set(source_ids),
                user_id=user_id,
            )
        if rules is not None:
            await self._repository.replace_rules(
                session,
                organization_id=label.organization_id,
                label_id=label.id,
                rules=[(rule.field_id, rule.match_value) for rule in rules],
            )

    async def _record(
        self,
        session: AsyncSession,
        label: DataScopeLabel,
        user_id: UUID | None,
        action: str,
        request_id: str | None,
    ) -> None:
        await self._audit.record(
            session,
            organization_id=label.organization_id,
            user_id=user_id,
            action=f"ai_security.data_scope.{action}",
            resource_type=_RESOURCE,
            resource_id=label.id,
            request_id=request_id,
            metadata={"scope_type": label.scope_type, "is_active": label.is_active},
        )

    async def _detail(
        self, session: AsyncSession, label: DataScopeLabel
    ) -> DataScopeDetailResponse:
        organization_id = label.organization_id
        return DataScopeDetailResponse(
            **label_response(label).model_dump(),
            collection_count=await self._repository.collection_count(
                session, organization_id=organization_id, label_id=label.id
            ),
            external_source_ids=await self._repository.source_ids(
                session, organization_id=organization_id, label_id=label.id
            ),
            metadata_rules=[
                MetadataRule(field_id=rule.field_id, match_value=rule.match_value)
                for rule in await self._repository.rules(
                    session, organization_id=organization_id, label_id=label.id
                )
            ],
        )
