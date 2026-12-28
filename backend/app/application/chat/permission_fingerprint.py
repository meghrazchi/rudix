"""Permission fingerprint of a chat run for the result caches (1.2.0, R12-08).

A hash of the indexed documents the principal may read and cite inside the run's resolved
scope, each with its change markers (last change time, trust status, current version,
chunk count). Retrieval and answer cache keys include it, so a
cached result is only ever served to a principal with exactly the same access over exactly
the same document versions: a grant, deny, collection or connector ACL change, a new or
deleted document, a reindex, or a trust-status change gives a new fingerprint.

The access check is the one the pipeline applies (``ResourceContextBatchBuilder`` contexts,
``Action.chat`` and ``Action.cite``); owners and admins bypass it as they do in retrieval.
A scope with more than ``max_documents`` indexed documents has no fingerprint (``None``):
the caches are skipped rather than reading an unbounded document list per question.
Documents kept from the assistant (``restricted_from_ai``) are never part of it.
The fingerprint holds ids and timestamps only, never document text.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.authorization_service import AuthorizationService
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.auth.resource_context_builder import (
    build_document_resource_contexts_batch,
    get_subject_accessible_collection_ids,
)
from app.domains.documents.services.ai_restriction import visible_to_ai
from app.models.document import Document
from app.models.enums import DocumentStatus

_BYPASS_ROLES = frozenset({"owner", "admin"})
# What a chat run checks (the default) and what the agent listing tools check (R13-06).
CHAT_ACTIONS: tuple[Action, Action] = (Action.chat, Action.cite)
LISTING_ACTIONS: tuple[Action, Action] = (Action.list, Action.view)
INDEXED_ONLY: tuple[str, ...] = (DocumentStatus.indexed.value,)
NOT_DELETED: tuple[str, ...] = tuple(
    status.value for status in DocumentStatus if status is not DocumentStatus.deleted
)
_authorization_service = AuthorizationService()


@dataclass(frozen=True)
class _DocumentRow:
    """The columns the resource-context builder reads, plus the change markers."""

    id: UUID
    uploaded_by_user_id: UUID | None
    connector_external_item_id: UUID | None
    ingestion_source: str | None
    updated_at: datetime
    status: str
    # Besides ``updated_at`` (which can repeat within one clock tick): the fields that change
    # what the document contributes to an answer.
    trust_status: str | None
    current_version_id: UUID | None
    chunk_count: int | None

    @property
    def marker(self) -> str:
        return (
            f"{self.updated_at.isoformat()}:{self.status}:{self.trust_status}:"
            f"{self.current_version_id}:{self.chunk_count}"
        )


def _digest(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


async def _load_rows(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    document_ids: Sequence[UUID] | None,
    statuses: Sequence[str],
    limit: int,
    for_ai: bool,
) -> list[_DocumentRow]:
    statement = select(
        Document.id,
        Document.uploaded_by_user_id,
        Document.connector_external_item_id,
        Document.ingestion_source,
        Document.updated_at,
        Document.status,
        Document.trust_status,
        Document.current_version_id,
        Document.chunk_count,
    ).where(
        Document.organization_id == organization_id,
        Document.status.in_(list(statuses)),
    )
    if for_ai:
        statement = statement.where(visible_to_ai())
    if document_ids is not None:
        statement = statement.where(Document.id.in_(list(document_ids)))
    result = await db_session.execute(statement.order_by(Document.id).limit(limit))
    return [_DocumentRow(*row) for row in result.all()]


async def _allowed_ids(
    db_session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID,
    user_roles: Sequence[str],
    rows: list[_DocumentRow],
    actions: tuple[Action, Action],
) -> tuple[set[str], set[str]]:
    """``(first, second)`` action's allowed document ids under the policy engine."""
    collection_ids = await get_subject_accessible_collection_ids(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        user_roles=list(user_roles),
    )
    contexts = await build_document_resource_contexts_batch(
        db_session,
        documents=rows,
        organization_id=organization_id,
        subject_accessible_collection_ids=collection_ids,
    )
    readable = await _authorization_service.filter_accessible_resources(
        principal, actions[0], contexts, db_session
    )
    citable = await _authorization_service.filter_accessible_resources(
        principal, actions[1], contexts, db_session
    )
    return (
        {ctx.resource_id for ctx in readable if ctx.resource_id is not None},
        {ctx.resource_id for ctx in citable if ctx.resource_id is not None},
    )


async def compute_permission_fingerprint(
    db_session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID,
    user_roles: Sequence[str],
    document_ids: Sequence[UUID] | None,
    max_documents: int,
    actions: tuple[Action, Action] = CHAT_ACTIONS,
    statuses: Sequence[str] = INDEXED_ONLY,
) -> str | None:
    """The fingerprint of the documents in scope the principal passes ``actions`` for
    (chat and cite by default), or ``None`` when the scope holds more than ``max_documents``
    documents of the given ``statuses`` (indexed only by default)."""
    if document_ids is not None and not document_ids:
        return _digest("empty")
    rows = await _load_rows(
        db_session,
        organization_id=organization_id,
        document_ids=document_ids,
        statuses=statuses,
        limit=max_documents + 1,
        for_ai=True,
    )
    if len(rows) > max_documents:
        return None
    if _BYPASS_ROLES.intersection(user_roles):
        mode = "bypass"
        readable = citable = {str(row.id) for row in rows}
    else:
        mode = "policy"
        readable, citable = await _allowed_ids(
            db_session,
            principal=principal,
            organization_id=organization_id,
            user_id=user_id,
            user_roles=user_roles,
            rows=rows,
            actions=actions,
        )
    parts = [
        f"{row.id}:{row.marker}:{int(str(row.id) in readable)}{int(str(row.id) in citable)}"
        for row in rows
        if str(row.id) in readable or str(row.id) in citable
    ]
    return _digest(f"{mode}|{','.join(parts)}")


async def readable_document_ids(
    db_session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID,
    user_roles: Sequence[str],
    max_documents: int,
    only_ids: Sequence[UUID] | None = None,
    for_ai: bool = False,
) -> list[str] | None:
    """Ids of the documents of the organization the principal may view (R14-08).

    ``only_ids`` restricts the check to those documents (no cap pressure from the rest).

    ``for_ai`` leaves out documents that a data scan policy keeps from the assistant.

    ``None`` means every document of the organization (owners and admins bypass the policy
    check, as in retrieval). Deleted documents are never included. At most ``max_documents``
    ids are returned (lowest ids first); the rest are left out, which only hides documents.
    """
    if _BYPASS_ROLES.intersection(user_roles):
        return None
    rows = await _load_rows(
        db_session,
        organization_id=organization_id,
        document_ids=only_ids,
        statuses=NOT_DELETED,
        limit=max_documents,
        for_ai=for_ai,
    )
    readable, _ = await _allowed_ids(
        db_session,
        principal=principal,
        organization_id=organization_id,
        user_id=user_id,
        user_roles=user_roles,
        rows=rows,
        actions=(Action.view, Action.list),
    )
    return sorted(readable)
