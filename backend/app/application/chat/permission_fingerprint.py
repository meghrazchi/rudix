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
from app.models.document import Document
from app.models.enums import DocumentStatus

_BYPASS_ROLES = frozenset({"owner", "admin"})
_authorization_service = AuthorizationService()


@dataclass(frozen=True)
class _DocumentRow:
    """The columns the resource-context builder reads, plus the change markers."""

    id: UUID
    uploaded_by_user_id: UUID | None
    connector_external_item_id: UUID | None
    updated_at: datetime
    # Besides ``updated_at`` (which can repeat within one clock tick): the fields that change
    # what the document contributes to an answer.
    trust_status: str | None
    current_version_id: UUID | None
    chunk_count: int | None

    @property
    def marker(self) -> str:
        return (
            f"{self.updated_at.isoformat()}:{self.trust_status}:"
            f"{self.current_version_id}:{self.chunk_count}"
        )


def _digest(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


async def _load_rows(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    document_ids: Sequence[UUID] | None,
    limit: int,
) -> list[_DocumentRow]:
    statement = select(
        Document.id,
        Document.uploaded_by_user_id,
        Document.connector_external_item_id,
        Document.updated_at,
        Document.trust_status,
        Document.current_version_id,
        Document.chunk_count,
    ).where(
        Document.organization_id == organization_id,
        Document.status == DocumentStatus.indexed.value,
    )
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
) -> tuple[set[str], set[str]]:
    """``(readable, citable)`` document ids under the policy engine."""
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
        principal, Action.chat, contexts, db_session
    )
    citable = await _authorization_service.filter_accessible_resources(
        principal, Action.cite, contexts, db_session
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
) -> str | None:
    """The fingerprint of the readable and citable documents in scope, or ``None`` when the
    scope holds more than ``max_documents`` indexed documents."""
    if document_ids is not None and not document_ids:
        return _digest("empty")
    rows = await _load_rows(
        db_session,
        organization_id=organization_id,
        document_ids=document_ids,
        limit=max_documents + 1,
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
        )
    parts = [
        f"{row.id}:{row.marker}:{int(str(row.id) in readable)}{int(str(row.id) in citable)}"
        for row in rows
        if str(row.id) in readable or str(row.id) in citable
    ]
    return _digest(f"{mode}|{','.join(parts)}")
