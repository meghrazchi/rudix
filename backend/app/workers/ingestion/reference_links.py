"""Hyperlinks of an extracted file, stored for the references builder (R14-05).

Best effort and only with document relations and ``GRAPH_REFERENCES_ENABLED`` on: a
failure here never fails the document. Logs carry the exception class and a count, never
a link (a link can carry a secret).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import update

from app.core.config import settings
from app.core.logging import get_logger
from app.core.settings.graph import document_relations_on
from app.domains.documents.extraction.reference_extractor import extract_document_links
from app.models.document import Document
from app.workers.ingestion.context import StageContext

logger = get_logger("ingestion.reference_links")

_LINK_TYPES = frozenset({"pdf", "docx"})


async def store_reference_links(ctx: StageContext, document: Any, path: Path) -> int | None:
    """Write the file's hyperlinks on the document; the count, or ``None`` if skipped."""
    if not (document_relations_on(settings) and settings.graph_references_enabled):
        return None
    if document.file_type not in _LINK_TYPES:
        return None
    try:
        links = extract_document_links(
            path, document.file_type, limit=int(settings.graph_reference_max_links)
        )
        async with ctx.deps.SessionLocal() as session:
            await session.execute(
                update(Document)
                .where(
                    Document.id == ctx.document_id,
                    Document.organization_id == document.organization_id,
                )
                .values(reference_links=links)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
    except Exception as exc:
        logger.warning(
            "ingestion.reference_links.failed",
            document_id=str(ctx.document_id),
            error_type=type(exc).__name__,
        )
        return None
    logger.info(
        "ingestion.reference_links.stored", document_id=str(ctx.document_id), count=len(links)
    )
    return len(links)
