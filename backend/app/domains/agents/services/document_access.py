"""Per-document authorization for the agent and MCP document tools (1.0.0, C1, R10-04).

The document tools used to check only that a document belongs to the caller's organisation.
The HTTP routes and the chat pipeline also run the policy engine (resource grants and
denies, collection visibility, connector ACLs), so a member could reach through an agent run
or the MCP surface a document the UI hides. These helpers run the same evaluation as
``GET /documents`` (``Action.list``), the document routes (``Action.view``), and the chat
citation filter (``Action.cite``). Owners and admins bypass it (policy-engine rule 5), as
they do everywhere else.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.authorization_service import AuthorizationService
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.auth.resource_context_builder import (
    build_document_resource_contexts_batch,
    get_subject_accessible_collection_ids,
)
from app.core.logging import get_logger
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.services.ai_restriction import drop_restricted_chunks
from app.models.document import Document

_ADMIN_ROLES = frozenset({"owner", "admin"})
_authorization_service = AuthorizationService()
_document_repository = DocumentRepository()
_logger = get_logger("agents.document_access")


class _ChunkWithDocument(Protocol):
    @property
    def document_id(self) -> UUID | str: ...


def bypasses_document_policy(principal: AuthenticatedPrincipal) -> bool:
    """Owners and admins (policy-engine rule 5)."""
    return bool(_ADMIN_ROLES.intersection(principal.roles or []))


def _user_uuid(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(str(principal.user_id))
    except (TypeError, ValueError):
        return None


async def filter_authorized_documents(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    documents: Sequence[Document],
    action: Action,
    for_people: bool = False,
) -> list[Document]:
    """The documents ``principal`` may ``action``, in their order (fails closed).

    Documents that a data scan policy keeps from the assistant are left out for every role,
    unless the result is shown to a person only (``for_people``)."""
    if not for_people:
        documents = [document for document in documents if not document.restricted_from_ai]
    if not documents:
        return []
    roles = list(principal.roles or [])
    if bypasses_document_policy(principal):
        return list(documents)
    user_id = _user_uuid(principal)
    collection_ids: list[str] = []
    if user_id is not None:
        collection_ids = await get_subject_accessible_collection_ids(
            session, organization_id=organization_id, user_id=user_id, user_roles=roles
        )
    contexts = await build_document_resource_contexts_batch(
        session,
        documents=list(documents),
        organization_id=organization_id,
        subject_accessible_collection_ids=collection_ids,
    )
    allowed = await _authorization_service.filter_accessible_resources(
        principal, action, contexts, session
    )
    allowed_ids = {ctx.resource_id for ctx in allowed if ctx.resource_id is not None}
    kept = [document for document in documents if str(document.id) in allowed_ids]
    if len(kept) != len(documents):
        _logger.info(
            "agents.document_access.filtered",
            organization_id=str(organization_id),
            user_id=principal.user_id,
            action=action.value,
            dropped_count=len(documents) - len(kept),
        )
    return kept


async def is_document_authorized(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    document: Document,
    action: Action,
) -> bool:
    allowed = await filter_authorized_documents(
        session,
        principal=principal,
        organization_id=organization_id,
        documents=[document],
        action=action,
    )
    return bool(allowed)


def _as_uuid(value: UUID | str) -> UUID | None:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


async def filter_chunks_by_document_access[ChunkT: _ChunkWithDocument](
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    chunks: Sequence[ChunkT],
    action: Action = Action.cite,
) -> list[ChunkT]:
    """The retrieved chunks whose document ``principal`` may ``action``, in their order.

    For the grounded tools when no ``document_ids`` narrow the search: retrieval then spans
    the whole organisation, as the chat pipeline's citation filter assumes. Fails closed: a
    chunk whose document is missing or whose id is malformed is dropped.
    """
    if bypasses_document_policy(principal):
        return await drop_restricted_chunks(session, organization_id=organization_id, chunks=chunks)
    if not chunks:
        return []
    unique_ids: list[UUID] = []
    for chunk in chunks:
        doc_uuid = _as_uuid(chunk.document_id)
        if doc_uuid is not None and doc_uuid not in unique_ids:
            unique_ids.append(doc_uuid)
    documents = await _document_repository.get_documents_by_ids(
        session, document_ids=unique_ids, organization_id=organization_id
    )
    allowed = await filter_authorized_documents(
        session,
        principal=principal,
        organization_id=organization_id,
        documents=documents,
        action=action,
    )
    allowed_ids = {document.id for document in allowed}
    return [chunk for chunk in chunks if _as_uuid(chunk.document_id) in allowed_ids]
