"""Which documents a person may read for an automation: at run, at delivery, and on every
read of a result (plan, 7.3).

This is the check of the chat pipeline, not an own query: the policy engine with resource
grants, collections, and source permissions (``document_access``), documents kept from the
assistant left out, and connector items that are still active (``SourceProvenanceService``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.connectors.services.source_provenance import SourceProvenanceService
from app.domains.documents.repositories.documents import DocumentRepository
from app.models.document import Document
from app.models.enums import DocumentStatus

_BATCH = 500
_documents = DocumentRepository()
_provenance = SourceProvenanceService()


@dataclass(frozen=True)
class _DocumentKey:
    """What ``filter_active_chunks`` needs; without a chunk ID it checks the document."""

    document_id: UUID


async def readable_documents(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    document_ids: Iterable[UUID],
) -> dict[UUID, Document]:
    """The documents of ``document_ids`` that are indexed and that ``principal`` may cite."""
    ids = list(dict.fromkeys(document_ids))
    readable: dict[UUID, Document] = {}
    for start in range(0, len(ids), _BATCH):
        batch = await _documents.get_documents_by_ids(
            session, document_ids=ids[start : start + _BATCH], organization_id=organization_id
        )
        indexed = [d for d in batch if d.status == DocumentStatus.indexed.value]
        active = await _provenance.filter_active_chunks(
            session,
            organization_id=organization_id,
            chunks=[_DocumentKey(document.id) for document in indexed],
        )
        active_ids = {key.document_id for key in active}
        allowed = await filter_authorized_documents(
            session,
            principal=principal,
            organization_id=organization_id,
            documents=[document for document in indexed if document.id in active_ids],
            action=Action.cite,
        )
        readable.update((document.id, document) for document in allowed)
    return readable
