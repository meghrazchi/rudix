"""Answer "may this member do that?" for administrators, with the data enforcement uses."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.access_rules import load_rules
from app.auth.authorization_service import AuthorizationService
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action, AuthorizationResult, ResourceContext, ResourceType
from app.auth.resource_context_builder import (
    build_document_resource_context,
    get_subject_accessible_collection_ids,
)
from app.models.collection import Collection
from app.models.document import Document
from app.models.organization_member import OrganizationMember

_authorization_service = AuthorizationService()


def _as_uuid(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


async def _resource(
    session: AsyncSession,
    *,
    organization_id: UUID,
    resource_type: ResourceType,
    resource_id: str | None,
    accessible_collections: list[str],
) -> ResourceContext:
    parsed = _as_uuid(resource_id)
    if resource_type is ResourceType.document and parsed is not None:
        document = await session.scalar(
            select(Document).where(
                Document.id == parsed, Document.organization_id == organization_id
            )
        )
        if document is not None:
            return await build_document_resource_context(
                session,
                document=document,
                organization_id=organization_id,
                subject_accessible_collection_ids=accessible_collections,
            )
    itself: list[str] = []
    if resource_type is ResourceType.collection and parsed is not None:
        known = await session.scalar(
            select(Collection.id).where(
                Collection.id == parsed, Collection.organization_id == organization_id
            )
        )
        itself = [str(known)] if known is not None else []
    rules = await load_rules(
        session,
        organization_id=organization_id,
        resource_ids={resource_type: {resource_id} if resource_id else set()},
    )
    return ResourceContext(
        resource_type=resource_type,
        resource_id=resource_id,
        organization_id=str(organization_id),
        collection_ids=itself,
        subject_accessible_collection_ids=accessible_collections,
        access_rules=rules.of(resource_type, resource_id),
    )


async def check_member_access(
    session: AsyncSession,
    *,
    organization_id: UUID,
    member: OrganizationMember,
    action: Action,
    resource_type: ResourceType,
    resource_id: str | None,
    request_id: str | None = None,
) -> AuthorizationResult:
    """The decision this member gets. Without ``resource_id``: for the type in general."""
    accessible = await get_subject_accessible_collection_ids(
        session,
        organization_id=organization_id,
        user_id=member.user_id,
        user_roles=[member.role],
    )
    resource = await _resource(
        session,
        organization_id=organization_id,
        resource_type=resource_type,
        resource_id=resource_id,
        accessible_collections=accessible,
    )
    principal = AuthenticatedPrincipal(
        user_id=str(member.user_id),
        organization_id=str(organization_id),
        roles=[member.role],
        auth_provider="access_check",
    )
    return await _authorization_service.authorize(
        principal, action, resource, session, request_id=request_id
    )
