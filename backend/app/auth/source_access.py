"""Item access from connected sources, as the policy engine needs it (C0a).

Two steps, both batched:

1. ``source_access_by_document`` says which documents are bound to source access, and through
   which items. A document is bound when every live source item with its content belongs to a
   connection with the ``enforced`` policy.
2. ``readable_item_ids`` says which of those items one person may read.

An item is readable when it is public in its source, when the person is on its reader list
(directly or through a group), or, for unknown access only, when the person made the
connection. Everything else is closed. Owners and admins never reach this check.

The person in a source is found by a verified address, or by the account the person linked by
signing in there (``connector_account_links``). A link counts in its own connection only.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.policy_engine import SourceAccess
from app.domains.connectors.schemas.access import AccessPrincipalKind, ItemAccessMode
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_access import (
    ExternalGroupMember,
    ExternalItemAccess,
    ExternalItemReader,
    ExternalPrincipal,
)
from app.models.connector_account_link import ConnectorAccountLink
from app.models.connector_source import SourceDocument
from app.models.document import Document
from app.models.enums import DocumentIngestionSource, DocumentStatus
from app.models.organization_member import OrganizationMember
from app.models.user import User


class SourceAccessPolicy(StrEnum):
    # Access is stored and reported; documents follow collections and roles only.
    record_only = "record_only"
    # People see what they can see in the source.
    enforced = "enforced"
    # An admin decided that everyone in the organization may see this source.
    open = "open"


async def source_access_by_document(
    session: AsyncSession, *, organization_id: UUID, documents: Sequence[Any]
) -> dict[str, SourceAccess]:
    """Documents bound to source access. Uploaded documents are never in the result.

    A synced document whose source item is gone (its connection was deleted) has no readers
    left, so it stays closed; it never turns into an uploaded document.
    """
    bound = {
        str(document.id): SourceAccess(item_ids=frozenset())
        for document in documents
        if document.connector_external_item_id is None
        and document.ingestion_source == DocumentIngestionSource.connector.value
    }
    primary = {
        document.id: document.connector_external_item_id
        for document in documents
        if document.connector_external_item_id is not None
    }
    if not primary:
        return bound
    links: dict[UUID, set[UUID]] = {doc_id: {item_id} for doc_id, item_id in primary.items()}
    linked = await session.execute(
        select(SourceDocument.document_id, SourceDocument.external_item_id).where(
            SourceDocument.organization_id == organization_id,
            SourceDocument.document_id.in_(primary),
        )
    )
    for document_id, item_id in linked:
        links[document_id].add(item_id)
    rows = await session.execute(
        select(ExternalItem.id, ExternalItem.deleted_at, ConnectorConnection.source_access_policy)
        .join(ConnectorConnection, ConnectorConnection.id == ExternalItem.connection_id)
        .where(
            ExternalItem.organization_id == organization_id,
            ExternalItem.id.in_(set().union(*links.values())),
        )
    )
    live: dict[UUID, bool] = {}
    policies: dict[UUID, str] = {}
    for item_id, deleted_at, policy in rows:
        live[item_id] = deleted_at is None
        policies[item_id] = policy

    for document_id, item_ids in links.items():
        # Without a live copy the last known access of the document's own item counts.
        relevant = {i for i in item_ids if live.get(i)} or {primary[document_id]}
        if all(
            policies.get(i, SourceAccessPolicy.enforced) == SourceAccessPolicy.enforced
            for i in relevant
        ):
            bound[str(document_id)] = SourceAccess(item_ids=frozenset(map(str, relevant)))
    return bound


def _principals_of(organization_id: UUID, user_id: UUID, email: str) -> Any:
    """Subquery: the person in each connection, and the groups they are in."""
    by_address = select(ExternalPrincipal.id).where(
        ExternalPrincipal.organization_id == organization_id,
        ExternalPrincipal.kind == AccessPrincipalKind.user.value,
        ExternalPrincipal.email == email,
    )
    by_link = (
        select(ExternalPrincipal.id)
        .join(
            ConnectorAccountLink,
            and_(
                ConnectorAccountLink.connection_id == ExternalPrincipal.connection_id,
                ConnectorAccountLink.provider_user_id == ExternalPrincipal.provider_id,
            ),
        )
        .where(
            ConnectorAccountLink.organization_id == organization_id,
            ConnectorAccountLink.user_id == user_id,
            ExternalPrincipal.organization_id == organization_id,
            ExternalPrincipal.kind == AccessPrincipalKind.user.value,
        )
    )
    # Two selects, not one with OR: each of them has its own index.
    people = by_address.union(by_link)
    groups = select(ExternalGroupMember.group_id).where(
        ExternalGroupMember.organization_id == organization_id,
        ExternalGroupMember.member_id.in_(people),
    )
    return by_address.union(by_link, groups)


async def _member_email(session: AsyncSession, organization_id: UUID, user_id: UUID) -> str | None:
    """The address of an active member of the organization, in lower case."""
    email: str | None = (
        await session.execute(
            select(func.lower(User.email))
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(
                OrganizationMember.organization_id == organization_id,
                User.id == user_id,
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    return email


def _readable_items(organization_id: UUID, user_id: UUID, email: str) -> Select[tuple[UUID]]:
    """The organization's items this person may read."""
    listed = (
        select(ExternalItemReader.id)
        .where(
            ExternalItemReader.external_item_id == ExternalItem.id,
            ExternalItemReader.principal_id.in_(_principals_of(organization_id, user_id, email)),
        )
        .exists()
    )
    mode = func.coalesce(ExternalItemAccess.mode, ItemAccessMode.unknown.value)
    return (
        select(ExternalItem.id)
        .join(ConnectorConnection, ConnectorConnection.id == ExternalItem.connection_id)
        .outerjoin(ExternalItemAccess, ExternalItemAccess.external_item_id == ExternalItem.id)
        .where(
            ExternalItem.organization_id == organization_id,
            or_(
                mode == ItemAccessMode.public_in_source.value,
                and_(mode == ItemAccessMode.restricted.value, listed),
                and_(
                    mode == ItemAccessMode.unknown.value,
                    ConnectorConnection.created_by_user_id == user_id,
                ),
            ),
        )
    )


async def readable_item_ids(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, item_ids: Collection[UUID]
) -> set[UUID]:
    """The items among ``item_ids`` that an active member of the organization may read."""
    if not item_ids:
        return set()
    email = await _member_email(session, organization_id, user_id)
    if email is None:
        return set()
    rows = await session.execute(
        _readable_items(organization_id, user_id, email).where(ExternalItem.id.in_(item_ids))
    )
    return set(rows.scalars())


async def count_readable_documents(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, email: str, connection_id: UUID
) -> int:
    """How many live documents of a connection the source shows to this person."""
    items = _readable_items(organization_id, user_id, email.lower()).where(
        ExternalItem.connection_id == connection_id, ExternalItem.deleted_at.is_(None)
    )
    count = await session.scalar(
        select(func.count(Document.id)).where(
            Document.organization_id == organization_id,
            Document.status != DocumentStatus.deleted.value,
            Document.connector_external_item_id.in_(items),
        )
    )
    return int(count or 0)
