"""Documents a data scan policy keeps from the assistant and the agents (R19-06).

``documents.restricted_from_ai`` in PostgreSQL decides. Every path that hands document text,
or a document's name, to a model checks it here or with ``visible_to_ai``, whatever the
caller's role and whether ``data_scan_policies_v2`` is on: a restriction ends only when a scan
or an administrator lifts it. People who may open the document still find and read it.

``excluded_from_search`` is an optimisation: vector search leaves out the first
``AI_SECURITY_SEARCH_EXCLUDE_MAX`` restricted documents, so they do not take places in the
top results that the check would then drop. It removes results only.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document

_CHUNK_SIZE = 500
_excluded: ContextVar[tuple[str, ...]] = ContextVar("ai_restricted_documents", default=())


def visible_to_ai() -> ColumnElement[bool]:
    return Document.restricted_from_ai.is_(False)


def _uuids(values: Iterable[Any]) -> list[UUID]:
    found: set[UUID] = set()
    for value in values:
        try:
            found.add(value if isinstance(value, UUID) else UUID(str(value)))
        except ValueError:
            continue
    return sorted(found)


async def visible_document_ids(
    session: AsyncSession, *, organization_id: UUID, document_ids: Collection[UUID | str]
) -> set[UUID]:
    """The ids of the organization's documents that a model may see (fails closed)."""
    ids = _uuids(document_ids)
    visible: set[UUID] = set()
    for start in range(0, len(ids), _CHUNK_SIZE):
        rows = await session.execute(
            select(Document.id).where(
                Document.organization_id == organization_id,
                Document.id.in_(ids[start : start + _CHUNK_SIZE]),
                visible_to_ai(),
            )
        )
        visible.update(rows.scalars().all())
    return visible


async def drop_restricted_chunks[ChunkT: Any](
    session: AsyncSession, *, organization_id: UUID, chunks: Sequence[ChunkT]
) -> list[ChunkT]:
    """``chunks`` without those of restricted or unknown documents, in their order."""
    if not chunks:
        return []
    visible = await visible_document_ids(
        session,
        organization_id=organization_id,
        document_ids={chunk.document_id for chunk in chunks},
    )
    allowed = {str(document_id) for document_id in visible}
    return [chunk for chunk in chunks if str(chunk.document_id) in allowed]


async def load_search_exclusions(
    session: AsyncSession, *, organization_id: UUID
) -> tuple[str, ...]:
    rows = await session.execute(
        select(Document.id)
        .where(Document.organization_id == organization_id, Document.restricted_from_ai)
        .order_by(Document.id)
        .limit(settings.ai_security_search_exclude_max)
    )
    return tuple(str(document_id) for document_id in rows.scalars().all())


@contextmanager
def excluded_from_search(document_ids: tuple[str, ...]) -> Iterator[None]:
    token = _excluded.set(document_ids)
    try:
        yield
    finally:
        _excluded.reset(token)


def search_exclusions() -> tuple[str, ...]:
    return _excluded.get()
