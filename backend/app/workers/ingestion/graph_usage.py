"""Per-document cost of graph extraction (R14-04).

Entity and relation extraction make one model call per batch of chunks. Each call is traced
by the provider layer (``trace_llm_call``, with the document id from the ``llm_task``
scope); this module writes one ``document.graph_extraction`` usage event per extraction run
with the summed tokens and catalogue cost, so the cost of a document's graph is queryable
like its embedding cost (``document.embedding``).

It is written inside the extraction's usage ledger, so the event names the key that paid
(``organization``, ``platform`` or ``mixed``). Nothing is written when no call completed.
The event carries ids and counts only, never text. A failure is logged with the exception
class only and never fails the extraction. A redelivered stage that runs the extraction
again makes new calls, and records them again.
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.domains.graph.services.extraction_routing import ExtractionRoute, ExtractionUsage

logger = get_logger("worker.ingestion")

GRAPH_EXTRACTION_EVENT = "document.graph_extraction"


async def record_extraction_usage(
    deps: Any, document: Any, usage: ExtractionUsage, *, route: ExtractionRoute
) -> bool:
    """Write the usage event of one extraction run; returns whether one was written."""
    if usage.calls == 0:
        return False
    try:
        async with deps.SessionLocal() as session:
            await deps.usage_repository.create_usage_event(
                session,
                organization_id=document.organization_id,
                user_id=document.uploaded_by_user_id,
                event_type=GRAPH_EXTRACTION_EVENT,
                model_name=usage.model_name or route.aux.model_name,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
                provider_key=usage.provider_key or route.aux.reported_provider_key,
                task_type=route.task_type,
                cached_input_tokens=usage.cached_input_tokens,
                metadata={"document_id": str(document.id), "llm_calls": usage.calls},
            )
            await session.commit()
    except Exception as exc:
        logger.warning(
            "ingestion.graph_extraction.usage_failed",
            document_id=str(document.id),
            organization_id=str(document.organization_id),
            error_type=type(exc).__name__,
        )
        return False
    return True
