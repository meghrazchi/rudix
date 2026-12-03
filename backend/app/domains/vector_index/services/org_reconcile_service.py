"""Re-embed documents the active organization generation is missing (1.1.0, R11-08 review).

Processes cache the organization's index state for ``VECTOR_INDEX_REGISTRY_CACHE_SECONDS``.
An ingestion worker whose cache still shows the generation as ``building`` writes a document
it finishes around activation only to the index the organization left (and drops the
document's row in the new generation); the finished build never revisits it. Before the
points of that index are purged, ``reconcile_active`` writes every indexed document the
active generation does not hold into it, the way the build does (vectors already in the
target are reused, each document is recorded with its usage event). ``purge_expired`` keeps
the left index while any document is still missing, so a document is never lost from both.

Running it again is safe: a recorded document is not pending any more, and point ids are
deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.llm_call_context import llm_usage_ledger
from app.core.logging import get_logger
from app.db.tenant_context import tenant_context_scope
from app.domains.vector_index.repositories import org_generations as repo
from app.domains.vector_index.services import org_index_service
from app.domains.vector_index.services import org_reindex_service as builder

logger = get_logger("vector_index.org")

USAGE_REASON = "org_embedding_reconcile"


@dataclass
class ReconcileResult:
    documents_written: int = 0
    # False when ``max_pages`` stopped it with documents left.
    finished: bool = True
    skipped_reason: str | None = None


async def reconcile_active(
    *,
    organization_id: UUID,
    qdrant_service: Any,
    embedding_service: Any,
    usage_repository: Any,
    max_pages: int | None = None,
) -> ReconcileResult:
    """Write the indexed documents the active generation does not hold into it."""
    result = ReconcileResult()
    if not org_index_service.enabled():
        result.skipped_reason = "disabled"
        return result
    with tenant_context_scope(organization_id):
        async with builder._session(organization_id) as session:
            rows = await repo.list_for_org(session, organization_id=organization_id)
            session.expunge_all()
        active = next((r for r in rows if r.state == "active"), None)
        if active is None:
            result.skipped_reason = "no_active_generation"
            return result
        target = org_index_service.to_target(active)
        pages = 0
        while True:
            async with builder._session(organization_id) as session:
                page = await repo.pending_documents(
                    session,
                    organization_id=organization_id,
                    generation_id=active.id,
                    limit=settings.vector_index_build_batch_documents,
                )
            if not page:
                break
            if max_pages is not None and pages >= max_pages:
                result.finished = False
                break
            for document in page:
                with llm_usage_ledger():
                    await builder._build_document(
                        target=target,
                        document=document,
                        qdrant_service=qdrant_service,
                        embedding_service=embedding_service,
                        usage_repository=usage_repository,
                        reason=USAGE_REASON,
                    )
                result.documents_written += 1
            pages += 1
    if result.documents_written:
        logger.info(
            "vector_index.org.reconciled",
            organization_id=str(organization_id),
            generation=active.generation,
            documents_written=result.documents_written,
        )
    return result
