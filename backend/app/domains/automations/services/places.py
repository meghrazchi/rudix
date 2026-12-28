"""Which documents an automation looks at now: the chosen place, narrowed to what its owner
may read (AU-06, AU-07)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.automations.errors import RunStopped
from app.domains.automations.schemas.choices import Place
from app.domains.automations.services.reading import readable_documents
from app.domains.chat.services.source_scope_service import SourceScopeService
from app.models.collection import Collection
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.document import Document
from app.models.enums import ConnectorConnectionStatus, DocumentStatus

Sessions = Callable[[], AbstractAsyncContextManager[AsyncSession]]

_BATCH = 500
# A connection in these states was taken away; ``error`` is a problem that may pass.
_GONE = (ConnectorConnectionStatus.disabled.value, ConnectorConnectionStatus.revoked.value)
_scopes = SourceScopeService()


@dataclass(frozen=True)
class Facts:
    """What recipes need of a document, without keeping database rows of a whole library."""

    document_id: UUID
    title: str
    # The text version: a new title, tag, or reindex of the same text is not a change.
    marker: str
    item_id: UUID | None
    created_at: datetime
    expiry_date: date | None
    review_date: date | None
    review_due_date: date | None
    review_owner_id: UUID | None


def _facts(document: Document) -> Facts:
    return Facts(
        document_id=document.id,
        title=document.filename,
        marker=(document.checksum or str(document.id))[:80],
        item_id=document.connector_external_item_id,
        created_at=document.created_at,
        expiry_date=document.expiry_date,
        review_date=document.review_date,
        review_due_date=document.review_due_date,
        review_owner_id=document.review_owner_id,
    )


async def check_place(session: AsyncSession, *, organization_id: UUID, place: Place) -> None:
    """Stop, and pause, when nothing that was chosen exists any more."""
    if place.mode == "collections":
        query = select(Collection.id).where(
            Collection.organization_id == organization_id, Collection.id.in_(place.collection_ids)
        )
    elif place.mode == "connections":
        query = select(ConnectorConnection.id).where(
            ConnectorConnection.organization_id == organization_id,
            ConnectorConnection.id.in_(place.connection_ids),
            ConnectorConnection.status.not_in(_GONE),
        )
    else:
        return
    if (await session.execute(query.limit(1))).first() is None:
        raise RunStopped("source_removed", pause=True)


async def place_ids(
    session: AsyncSession, *, principal: AuthenticatedPrincipal, organization_id: UUID, place: Place
) -> list[UUID]:
    """Indexed documents of the place, before the read check."""
    if place.mode == "documents":
        return list(place.document_ids)
    scope = place.source_scope()
    if scope is None:
        rows = await session.execute(
            select(Document.id)
            .where(
                Document.organization_id == organization_id,
                Document.status == DocumentStatus.indexed.value,
            )
            .order_by(Document.id)
        )
        return list(rows.scalars().all())
    resolved = await _scopes.resolve_document_ids(
        session,
        organization_id=organization_id,
        user_id=UUID(principal.user_id),
        user_roles=list(principal.roles),
        source_scope=scope,
    )
    return resolved.document_ids or []


async def read_facts(
    sessions: Sessions,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    document_ids: list[UUID],
) -> dict[UUID, Facts]:
    """Facts of the readable documents, one short session per batch."""
    found: dict[UUID, Facts] = {}
    for start in range(0, len(document_ids), _BATCH):
        async with sessions() as session:
            readable = await readable_documents(
                session,
                principal=principal,
                organization_id=organization_id,
                document_ids=document_ids[start : start + _BATCH],
            )
            found.update((key, _facts(document)) for key, document in readable.items())
    return found


async def resolve_place(
    sessions: Sessions,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    place: Place,
) -> list[UUID]:
    """Indexed documents of a place that still exists."""
    async with sessions() as session:
        await check_place(session, organization_id=organization_id, place=place)
        return await place_ids(
            session, principal=principal, organization_id=organization_id, place=place
        )


async def read_place(
    sessions: Sessions,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    place: Place,
    document_ids: list[UUID],
) -> dict[UUID, Facts]:
    """The readable ones of ``resolve_place``. Losing all chosen documents pauses."""
    found = await read_facts(
        sessions, principal=principal, organization_id=organization_id, document_ids=document_ids
    )
    if place.mode == "documents" and not found:
        await _stop_if_lost(sessions, organization_id=organization_id, document_ids=document_ids)
    return found


async def source_names(
    sessions: Sessions, *, organization_id: UUID, item_ids: list[UUID]
) -> dict[UUID, str]:
    """The name of the connection each connector item came from."""
    names: dict[UUID, str] = {}
    if item_ids:
        async with sessions() as session:
            rows = await session.execute(
                select(ExternalItem.id, ConnectorConnection.display_name)
                .join(ConnectorConnection, ConnectorConnection.id == ExternalItem.connection_id)
                .where(
                    ExternalItem.organization_id == organization_id, ExternalItem.id.in_(item_ids)
                )
            )
            names = {row[0]: row[1] for row in rows.all()}
    return names


async def _stop_if_lost(
    sessions: Sessions, *, organization_id: UUID, document_ids: list[UUID]
) -> None:
    """A document that is being indexed again right now is not a lost one."""
    async with sessions() as session:
        waiting = await session.execute(
            select(Document.id)
            .where(
                Document.organization_id == organization_id,
                Document.id.in_(document_ids),
                Document.status.in_(
                    (DocumentStatus.uploaded.value, DocumentStatus.processing.value)
                ),
            )
            .limit(1)
        )
        if waiting.first() is None:
            raise RunStopped("place_not_readable", pause=True)
