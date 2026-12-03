"""graph_relations stage: document relations from metadata, after ``finalize`` (R14-03).

Builds the relations Postgres implies for the document (versions, duplicates, collections,
folders, topics, near duplicates, co-citations) and writes the difference to Neo4j. It makes
no model call, so it runs whenever ``ENTERPRISE_GRAPH_ENABLED`` is on, with entity
extraction on or off, and it is independent of ``graph_extract`` (a failure of either does
not affect the other). Like ``graph_extract`` it runs only when document state is persisted.

The document is already ``indexed`` here and a graph failure never fails it: the outcome is
recorded in ``documents.graph_relations_status`` and in the stage metrics (counts and a
status, no text), and the stage always completes. Re-running it is idempotent: the sync
writes only the difference between Postgres and the graph.
"""

from __future__ import annotations

from uuid import UUID

from app.application.graph.relation_sync import run_relation_sync
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.stages.base import StageOutcome


async def run(ctx: StageContext) -> StageOutcome:
    outcome = await run_relation_sync(
        ctx.deps.SessionLocal,
        organization_id=UUID(ctx.organization_id),
        document_id=ctx.document_id,
    )
    ctx.log_stage("graph_relations", outcome.status.value, **outcome.counts)
    return StageOutcome(metrics=outcome.as_metrics())
