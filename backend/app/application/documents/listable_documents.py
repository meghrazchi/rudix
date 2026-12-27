"""Which documents a person can list, for totals and paging that match what they see.

Members see the documents the policy engine allows (``Action.list``). A total counted in SQL
would tell them about hidden files, and one counted on the current page is too small.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.authorization_service import AuthorizationService
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.auth.resource_context_builder import (
    build_document_resource_contexts_batch,
    get_subject_accessible_collection_ids,
)
from app.domains.collections.repositories.collections import CollectionRepository
from app.domains.documents.repositories.documents import DocumentAccessRow
from app.models.enums import DocumentStatus

# Above this the access check of every document would make a list request slow.
MAX_CHECKED_DOCUMENTS = 5000
_BYPASS_ROLES = frozenset({"owner", "admin"})
_authorization_service = AuthorizationService()
_collections = CollectionRepository()


def lists_every_document(principal: AuthenticatedPrincipal) -> bool:
    """Owners and admins bypass the document policy."""
    return bool(_BYPASS_ROLES.intersection(principal.roles or []))


def lists_every_member(principal: AuthenticatedPrincipal) -> bool:
    """Whether a collection's documents are shown without a check of each one: to owners and
    admins, and to API credentials, which have no role; their collection scope admits them."""
    return lists_every_document(principal) or principal.api_key_permissions is not None


async def listable_ids(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID,
    rows: Sequence[DocumentAccessRow],
) -> set[UUID]:
    """The documents of ``rows`` the principal may list."""
    if not rows:
        return set()
    collection_ids = await get_subject_accessible_collection_ids(
        session,
        organization_id=organization_id,
        user_id=user_id,
        user_roles=list(principal.roles or []),
    )
    contexts = await build_document_resource_contexts_batch(
        session,
        documents=list(rows),
        organization_id=organization_id,
        subject_accessible_collection_ids=collection_ids,
    )
    allowed = await _authorization_service.filter_accessible_resources(
        principal, Action.list, contexts, session
    )
    allowed_ids = {context.resource_id for context in allowed}
    return {row.id for row in rows if str(row.id) in allowed_ids}


async def collection_document_counts(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID,
    collection_ids: Sequence[UUID],
) -> dict[UUID, tuple[int, int]]:
    """``{collection_id: (documents, indexed documents)}`` as the principal sees them.

    Collections without documents are absent. With more than ``MAX_CHECKED_DOCUMENTS``
    documents in them, the counts are those of the collections, not of the person.
    """
    if not lists_every_member(principal):
        members = await _collections.list_member_access_rows(
            session,
            organization_id=organization_id,
            collection_ids=collection_ids,
            limit=MAX_CHECKED_DOCUMENTS + 1,
        )
        if len(members) <= MAX_CHECKED_DOCUMENTS:
            unique = {row.id: row for _, row in members}
            allowed = await listable_ids(
                session,
                principal=principal,
                organization_id=organization_id,
                user_id=user_id,
                rows=list(unique.values()),
            )
            seen = [(cid, row.status) for cid, row in members if row.id in allowed]
            totals = Counter(cid for cid, _ in seen)
            indexed = Counter(cid for cid, st in seen if st == DocumentStatus.indexed.value)
            return {cid: (total, indexed[cid]) for cid, total in totals.items()}
    return await _collections.count_documents_by_collection_ids(
        session, organization_id=organization_id, collection_ids=list(collection_ids)
    )
