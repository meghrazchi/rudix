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
from app.models.document import Document

_ADMIN_ROLES = frozenset({"owner", "admin"})
_authorization_service = AuthorizationService()
_logger = get_logger("agents.document_access")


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
) -> list[Document]:
    """The documents ``principal`` may ``action``, in their order (fails closed)."""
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
