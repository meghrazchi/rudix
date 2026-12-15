"""Rebuild of the derived full-text vectors of imported chunks (R17-07).

``text_search_vector`` is a generated column: PostgreSQL fills it on insert. ``fts_vector`` is
written by the application (``to_tsvector(fts_config, text)``), so the importer sets it after
the chunk rows are in, with the configuration stored on each chunk (``simple`` when unset).
SQLite (tests) has no text search; the statement is only built for PostgreSQL.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Table, cast, func, update
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.services.fts_config import FTS_CONFIG_FALLBACK


def fts_update_statement(chunks: Table, ids: Sequence[Any]) -> Any:
    config = cast(func.coalesce(chunks.c.fts_config, FTS_CONFIG_FALLBACK), REGCONFIG)
    return (
        update(chunks)
        .where(chunks.c.id.in_(list(ids)))
        .values(fts_vector=func.to_tsvector(config, func.coalesce(chunks.c.text, "")))
    )


async def rebuild_fts(session: AsyncSession, chunks: Table, ids: Sequence[Any]) -> bool:
    """Rebuild the vectors of ``ids``; False (nothing done) when the database has no FTS."""
    if not ids or session.get_bind().dialect.name != "postgresql":
        return False
    await session.execute(fts_update_statement(chunks, ids))
    return True
