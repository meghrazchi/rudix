"""Read-only document relation tools for agent runs and MCP (R14-09).

- ``get_related_documents``: documents related to one document in the relationship graph,
  page by page, one compact row each (ID, file name, relation type, reason code, scores, a
  short anchor).
- ``explain_relation``: how two documents are connected: the shortest relation path (at most
  three hops) with a reason code per step.

Both apply the same rules as the document relation API (R14-08): the ``graph:view``
permission, view access to the given documents under the policy engine (a document the
caller may not view looks exactly like a missing one), and a traversal limited to the
documents the caller may view, so no result names a document the caller could not open.
They return identifiers, file names, codes and scores, never chunk text. A disabled or
unreachable graph is ``tool_unavailable``; the cause is never returned.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.graph.document_relation_api import (
    DocumentNotReadableError,
    DocumentRelationApiService,
    InvalidRelationRequestError,
    RelationsUnavailableError,
)
from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.auth.permission_service import PermissionService
from app.auth.policy_engine import Action
from app.core.config import settings
from app.core.settings.graph import document_relations_on
from app.db.session import SessionLocal
from app.domains.agents.schemas import ToolCall
from app.domains.agents.services.document_access import is_document_authorized
from app.domains.agents.services.document_navigation_tools import (
    _int_argument,
    _organization_uuid,
    _uuid_argument,
)
from app.domains.agents.services.tool_errors import ToolUnavailableError
from app.domains.agents.services.tool_input_schemas import HIDDEN_STATUSES, RELATION_TYPE_NAMES
from app.domains.agents.services.tool_registry import ToolRegistry
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.graph.repositories.document_relation_queries import GraphReadFailed
from app.domains.graph.schemas.document_relation_reads import MAX_PATH_HOPS
from app.models.organization_member import OrganizationMember
from app.models.permissions import PermissionType

RELATED_LIMIT_DEFAULT = 10
RELATED_LIMIT_MAX = 20
RELATED_OFFSET_MAX = 200
TOOL_ANCHOR_MAX_CHARS = 120
_GRAPH_VIEW = PermissionType.graph_view.value


def _types_argument(value: object) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not value or len(value) > len(RELATION_TYPE_NAMES):
        raise ValueError("types must be a non-empty array of relation types")
    names: list[str] = []
    for raw in value:
        if not isinstance(raw, str) or raw not in RELATION_TYPE_NAMES:
            raise ValueError("types must contain document relation types only")
        if raw not in names:
            names.append(raw)
    return names


def _user_uuid(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.user_id))
    except ValueError as exc:
        raise AuthorizationError("Principal user context is invalid") from exc


class DocumentRelationToolService:
    """Handlers of ``get_related_documents`` and ``explain_relation``."""

    def __init__(
        self,
        *,
        api: DocumentRelationApiService | None = None,
        document_repository: DocumentRepository | None = None,
        permission_service: PermissionService | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._api = api or DocumentRelationApiService(for_ai=True)
        self._documents = document_repository or DocumentRepository()
        self._permissions = permission_service or PermissionService()
        self._session_factory = session_factory or SessionLocal

    @staticmethod
    def _require_graph() -> None:
        if not document_relations_on(settings):
            raise ToolUnavailableError("document relations disabled")

    async def _require_graph_view(
        self, session: AsyncSession, principal: AuthenticatedPrincipal, organization_id: UUID
    ) -> None:
        """The ``graph:view`` permission, resolved as ``require_permission`` resolves it."""
        if principal.api_key_permissions is not None:
            granted = _GRAPH_VIEW in principal.api_key_permissions
        else:
            custom_role_id = await session.scalar(
                select(OrganizationMember.custom_role_id).where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id == _user_uuid(principal),
                )
            )
            permissions = await self._permissions.get_user_permissions(
                session,
                roles=list(principal.roles),
                custom_role_id=custom_role_id,
                organization_id=organization_id,
            )
            granted = _GRAPH_VIEW in permissions
        if not granted:
            raise AuthorizationError("Graph view permission is required")

    async def _require_document(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        document_id: UUID,
    ) -> None:
        document = await self._documents.get_document(
            session, document_id=document_id, organization_id=organization_id
        )
        if (
            document is None
            or document.status in HIDDEN_STATUSES
            or not await is_document_authorized(
                session,
                principal=principal,
                organization_id=organization_id,
                document=document,
                action=Action.view,
            )
        ):
            raise AuthorizationError("Document not found or inaccessible")

    async def get_related_documents(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        organization_id = _organization_uuid(principal)
        user_id = _user_uuid(principal)
        arguments = call.arguments
        document_id = _uuid_argument(arguments.get("document_id"), name="document_id")
        types = _types_argument(arguments.get("types"))
        limit = _int_argument(
            arguments.get("limit"),
            name="limit",
            default=RELATED_LIMIT_DEFAULT,
            minimum=1,
            maximum=RELATED_LIMIT_MAX,
        )
        offset = _int_argument(
            arguments.get("offset"), name="offset", default=0, minimum=0, maximum=RELATED_OFFSET_MAX
        )
        self._require_graph()
        async with self._session_factory() as session:
            await self._require_graph_view(session, principal, organization_id)
            await self._require_document(session, principal, organization_id, document_id)
            try:
                response = await self._api.related(
                    session,
                    principal,
                    organization_id=organization_id,
                    user_id=user_id,
                    document_id=document_id,
                    types=types,
                    limit=limit,
                    offset=offset,
                )
            except (RelationsUnavailableError, GraphReadFailed) as exc:
                raise ToolUnavailableError("document relations unavailable") from exc
            except InvalidRelationRequestError as exc:
                raise ValueError("relation request is not supported") from exc
        items: list[dict[str, Any]] = []
        for group in response.groups:
            for item in group.items:
                row: dict[str, Any] = {
                    "document_id": item.document.document_id,
                    "filename": item.document.filename,
                    "file_type": item.document.file_type,
                    "relation_type": item.relation_type.value,
                    "reason": item.reason,
                    "direction": item.direction,
                    "confidence": item.confidence,
                    "score": round(item.score, 4),
                }
                anchor = item.evidence.anchor
                if anchor:
                    row["anchor"] = anchor[:TOOL_ANCHOR_MAX_CHARS]
                items.append(row)
        return {
            "document_id": str(document_id),
            "offset": offset,
            "limit": limit,
            "has_more": response.has_more,
            "next_offset": offset + limit if response.has_more else None,
            "items": items,
        }

    async def explain_relation(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        organization_id = _organization_uuid(principal)
        user_id = _user_uuid(principal)
        arguments = call.arguments
        from_id = _uuid_argument(arguments.get("from_document_id"), name="from_document_id")
        to_id = _uuid_argument(arguments.get("to_document_id"), name="to_document_id")
        if from_id == to_id:
            raise ValueError("from_document_id and to_document_id must differ")
        max_hops = _int_argument(
            arguments.get("max_hops"),
            name="max_hops",
            default=MAX_PATH_HOPS,
            minimum=1,
            maximum=MAX_PATH_HOPS,
        )
        self._require_graph()
        async with self._session_factory() as session:
            await self._require_graph_view(session, principal, organization_id)
            # Same hidden-status and view rules as get_related_documents, for both ends.
            for document_id in (from_id, to_id):
                await self._require_document(session, principal, organization_id, document_id)
            try:
                path = await self._api.path(
                    session,
                    principal,
                    organization_id=organization_id,
                    user_id=user_id,
                    from_document_id=from_id,
                    to_document_id=to_id,
                    max_hops=max_hops,
                    types=None,
                )
            except DocumentNotReadableError as exc:
                raise AuthorizationError("Document not found or inaccessible") from exc
            except (RelationsUnavailableError, GraphReadFailed) as exc:
                raise ToolUnavailableError("document relations unavailable") from exc
        return {
            "from_document_id": path.from_document_id,
            "to_document_id": path.to_document_id,
            "found": path.found,
            "hops": path.hops,
            "documents": [
                {"document_id": ref.document_id, "filename": ref.filename} for ref in path.documents
            ],
            "steps": [
                {
                    "from_document_id": edge.from_document_id,
                    "to_document_id": edge.to_document_id,
                    "relation_type": edge.relation_type.value,
                    "reason": edge.reason,
                    "confidence": edge.confidence,
                }
                for edge in path.edges
            ],
        }


def register_document_relation_handlers(
    *,
    registry: ToolRegistry,
    service: DocumentRelationToolService | None = None,
) -> DocumentRelationToolService:
    """Register the relation handlers for the specs the registry holds."""
    resolved = service or DocumentRelationToolService()
    for name, handler in (
        ("get_related_documents", resolved.get_related_documents),
        ("explain_relation", resolved.explain_relation),
    ):
        if registry.get_spec(name) is not None:
            registry.register_handler(tool_name=name, handler=handler)
    return resolved
