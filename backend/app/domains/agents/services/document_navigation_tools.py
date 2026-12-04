"""Compact read-only navigation tools for agent runs (R13-02).

- ``list_documents``: accessible documents page by page, one compact row each; documents
  being deleted or deleted are never listed, and only callers that bypass the document
  policy get ``total``.
- ``get_document_outline``: one indexed document's sections (or pages) in order, with page
  ranges, chunk counts, and the first chunk ID of each; no chunk text.
- ``read_chunks``: the text of chunks the model asks for by ID, capped per call by
  ``AGENT_READ_CHUNKS_MAX_TOKENS``; readable chunks left over once the cap is used up are
  listed under ``deferred_chunk_ids`` so the model can ask for them again.

They apply the same organization scoping and per-document policy as the document
intelligence tools (``document_access``): ``list`` for listings, ``view`` for an outline,
``cite`` for chunk text. A chunk that is missing, in another organization, in an inactive
index version, in a document that is not indexed, or in a document the principal may not
cite is listed under ``unavailable_chunk_ids`` without saying which. Chunk text is returned
under ``passage`` (a content key such as ``text`` would be redacted by the executor);
trace redaction (``trace_redaction``) removes ``passage`` at any depth.
"""

from __future__ import annotations

import math
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.core.config import settings
from app.db.session import SessionLocal
from app.domains.agents.schemas import ToolCall
from app.domains.agents.services.document_access import (
    bypasses_document_policy,
    filter_authorized_documents,
    is_document_authorized,
)
from app.domains.agents.services.tool_input_schemas import HIDDEN_STATUSES, LISTABLE_STATUSES
from app.domains.agents.services.tool_registry import ToolRegistry
from app.domains.documents.repositories.chunk_reads import ChunkOutlineRow, ChunkReadRepository
from app.domains.documents.repositories.documents import DocumentRepository
from app.models.enums import DocumentStatus

CHARS_PER_TOKEN = 4
MAX_READ_CHUNK_IDS = 10
LIST_LIMIT_MAX = 50
OUTLINE_LIMIT_DEFAULT = 40
OUTLINE_LIMIT_MAX = 100
OUTLINE_TITLE_MAX_CHARS = 120
_OFFSET_MAX = 100_000


def _int_argument(value: object, *, name: str, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _uuid_argument(value: object, *, name: str) -> UUID:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a UUID string")
    try:
        return UUID(value.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a UUID string") from exc


def _chunk_ids_argument(value: object) -> list[UUID]:
    if not isinstance(value, list) or not value:
        raise ValueError("chunk_ids must be a non-empty array of UUID strings")
    if len(value) > MAX_READ_CHUNK_IDS:
        raise ValueError(f"chunk_ids accepts at most {MAX_READ_CHUNK_IDS} IDs")
    chunk_ids: list[UUID] = []
    for raw in value:
        chunk_id = _uuid_argument(raw, name="chunk_ids[]")
        if chunk_id not in chunk_ids:
            chunk_ids.append(chunk_id)
    return chunk_ids


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def cap_passage(text: str, remaining_tokens: int) -> tuple[str, bool, int]:
    """The passage within ``remaining_tokens`` (estimated), whether it was cut, and the
    tokens it uses. Whitespace is collapsed; a cut passage ends with an ellipsis."""
    normalized = " ".join(text.split())
    needed = math.ceil(len(normalized) / CHARS_PER_TOKEN)
    if needed <= remaining_tokens:
        return normalized, False, needed
    if remaining_tokens <= 0:
        return "", True, 0
    cut = normalized[: remaining_tokens * CHARS_PER_TOKEN - 1].rstrip()
    return f"{cut}…", True, remaining_tokens


def outline_sections(rows: list[ChunkOutlineRow]) -> tuple[str, list[dict[str, Any]]]:
    """Group consecutive chunks by section path when the document has any, else by page."""
    by_section = any(row.section_path for row in rows)
    groups: list[dict[str, Any]] = []
    last_key: object = object()
    for row in rows:
        key = row.section_path if by_section else row.page_number
        if not groups or key != last_key:
            title = row.section_path if by_section else None
            groups.append(
                {
                    "title": title[:OUTLINE_TITLE_MAX_CHARS] if title else None,
                    "first_chunk_id": str(row.chunk_id),
                    "page_start": row.page_number,
                    "page_end": row.page_number,
                    "chunk_count": 0,
                }
            )
            last_key = key
        group = groups[-1]
        group["chunk_count"] += 1
        if row.page_number is not None:
            start = group["page_start"]
            end = group["page_end"]
            group["page_start"] = row.page_number if start is None else min(start, row.page_number)
            group["page_end"] = row.page_number if end is None else max(end, row.page_number)
    return ("section" if by_section else "page"), groups


class DocumentNavigationToolService:
    """Handlers of ``list_documents``, ``get_document_outline``, and ``read_chunks``."""

    def __init__(
        self,
        *,
        document_repository: DocumentRepository | None = None,
        chunk_repository: ChunkReadRepository | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._documents = document_repository or DocumentRepository()
        self._chunks = chunk_repository or ChunkReadRepository()
        self._session_factory = session_factory or SessionLocal

    async def list_documents(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        organization_id = _organization_uuid(principal)
        arguments = call.arguments
        status = arguments.get("status")
        if status is not None and status not in LISTABLE_STATUSES:
            raise ValueError("status must be a listable document status")
        limit = _int_argument(
            arguments.get("limit"), name="limit", default=20, minimum=1, maximum=LIST_LIMIT_MAX
        )
        offset = _int_argument(
            arguments.get("offset"), name="offset", default=0, minimum=0, maximum=_OFFSET_MAX
        )
        async with self._session_factory() as session:
            documents = await self._documents.list_documents(
                session,
                organization_id=organization_id,
                status=status,
                exclude_statuses=HIDDEN_STATUSES,
                limit=limit,
                offset=offset,
                sort_by="updated_at",
                sort_order="desc",
            )
            org_total = await self._documents.count_documents(
                session,
                organization_id=organization_id,
                status=status,
                exclude_statuses=HIDDEN_STATUSES,
            )
            # Paging follows the unfiltered page, as ``search_documents`` and ``GET
            # /documents`` do. Only callers that bypass the document policy get ``total``:
            # a member's org-wide count would reveal documents they may not list.
            has_more = offset + len(documents) < org_total
            paging: dict[str, Any] = {}
            if bypasses_document_policy(principal):
                paging["total"] = org_total
            else:
                documents = await filter_authorized_documents(
                    session,
                    principal=principal,
                    organization_id=organization_id,
                    documents=documents,
                    action=Action.list,
                )
        return {
            "offset": offset,
            "limit": limit,
            **paging,
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
            "items": [
                {
                    "document_id": str(document.id),
                    "filename": document.filename,
                    "file_type": document.file_type,
                    "status": document.status,
                    "page_count": document.page_count,
                    "updated_at": _iso(document.updated_at),
                }
                for document in documents
            ],
        }

    async def get_document_outline(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        organization_id = _organization_uuid(principal)
        arguments = call.arguments
        document_id = _uuid_argument(arguments.get("document_id"), name="document_id")
        limit = _int_argument(
            arguments.get("limit"),
            name="limit",
            default=OUTLINE_LIMIT_DEFAULT,
            minimum=1,
            maximum=OUTLINE_LIMIT_MAX,
        )
        offset = _int_argument(
            arguments.get("offset"), name="offset", default=0, minimum=0, maximum=_OFFSET_MAX
        )
        async with self._session_factory() as session:
            document = await self._documents.get_document(
                session, document_id=document_id, organization_id=organization_id
            )
            # A denied or non-indexed document looks exactly like a missing one, so the
            # outline lists only chunks that ``read_chunks`` can return.
            if (
                document is None
                or document.status != DocumentStatus.indexed.value
                or not await is_document_authorized(
                    session,
                    principal=principal,
                    organization_id=organization_id,
                    document=document,
                    action=Action.view,
                )
            ):
                raise AuthorizationError("Document not found or inaccessible")
            rows = await self._chunks.list_outline_rows(
                session,
                organization_id=organization_id,
                document_id=document.id,
                index_version=settings.document_index_version,
            )
        outline_by, sections = outline_sections(rows)
        page = sections[offset : offset + limit]
        return {
            "document_id": str(document.id),
            "filename": document.filename,
            "status": document.status,
            "outline_by": outline_by,
            "offset": offset,
            "limit": limit,
            "total": len(sections),
            "has_more": offset + len(page) < len(sections),
            "items": page,
        }

    async def read_chunks(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        organization_id = _organization_uuid(principal)
        chunk_ids = _chunk_ids_argument(call.arguments.get("chunk_ids"))
        async with self._session_factory() as session:
            pairs = await self._chunks.get_chunks_with_documents(
                session,
                organization_id=organization_id,
                chunk_ids=chunk_ids,
                index_versions=settings.active_index_versions,
            )
            documents = list(
                {
                    document.id: document
                    for _, document in pairs
                    if document.status == DocumentStatus.indexed.value
                }.values()
            )
            allowed = await filter_authorized_documents(
                session,
                principal=principal,
                organization_id=organization_id,
                documents=documents,
                action=Action.cite,
            )
        allowed_ids = {document.id for document in allowed}
        token_cap = settings.agent_read_chunks_max_tokens
        remaining = token_cap
        items: list[dict[str, Any]] = []
        deferred: list[str] = []
        for chunk, document in pairs:
            if document.id not in allowed_ids:
                continue
            if remaining <= 0:
                # The cap is used up: the model can ask for these IDs again in a new call.
                deferred.append(str(chunk.id))
                continue
            passage, truncated, used = cap_passage(chunk.text, remaining)
            remaining -= used
            items.append(
                {
                    "chunk_id": str(chunk.id),
                    "document_id": str(document.id),
                    "filename": document.filename,
                    "page_number": chunk.page_number,
                    "chunk_index": chunk.chunk_index,
                    "passage": passage,
                    "truncated": truncated,
                }
            )
        known = {item["chunk_id"] for item in items} | set(deferred)
        return {
            "token_cap": token_cap,
            "items": items,
            "deferred_chunk_ids": deferred,
            "unavailable_chunk_ids": [
                str(chunk_id) for chunk_id in chunk_ids if str(chunk_id) not in known
            ],
        }


def _organization_uuid(principal: AuthenticatedPrincipal) -> UUID:
    if principal.organization_id is None:
        raise AuthorizationError("No active organization context for principal")
    try:
        return UUID(principal.organization_id)
    except ValueError as exc:
        raise AuthorizationError("Principal organization context is invalid") from exc


def register_document_navigation_handlers(
    *,
    registry: ToolRegistry,
    service: DocumentNavigationToolService | None = None,
) -> DocumentNavigationToolService:
    """Register the navigation handlers for the specs the registry holds."""
    resolved = service or DocumentNavigationToolService()
    for name, handler in (
        ("list_documents", resolved.list_documents),
        ("get_document_outline", resolved.get_document_outline),
        ("read_chunks", resolved.read_chunks),
    ):
        if registry.get_spec(name) is not None:
            registry.register_handler(tool_name=name, handler=handler)
    return resolved
