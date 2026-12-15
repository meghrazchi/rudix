"""Vectors of the organization's active index generation (R17-05, decision D14).

A Qdrant scroll filtered on ``organization_id`` over the active generation: the
organization's own generation when it has one (R11-08), else the platform generation or the
legacy collection. Rows are ``{id, vector, payload}`` in ``vectors/<generation>.ndjson``.
The manifest records the embedding model, vector size and distance so the importer can
reuse the vectors only when the target matches. The point count is compared with the number of
exported chunks and any difference is noted in ``report.json``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from qdrant_client.http import models as qm

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.portability.archive import ArchiveWriter, EmbeddingInfo
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.export.findings import Findings
from app.domains.portability.services.export.progress import ExportCancelled, ProgressTracker
from app.domains.vector_index.services import generation_service, org_index_service
from app.domains.vector_index.services.generation_service import GenerationTarget

PAGE_SIZE: Final[int] = 256
_logger = get_logger("portability.export")


@dataclass(frozen=True, slots=True)
class VectorSource:
    label: str  # file name stem, e.g. "org-gen3", "platform-gen2" or "legacy"
    target: GenerationTarget


async def resolve_source(organization_id: UUID) -> VectorSource:
    org_state = await org_index_service.org_state(organization_id)
    if org_state is not None and org_state.active is not None:
        return VectorSource(f"org-gen{org_state.active.generation}", org_state.active)
    snapshot = await generation_service.registry.snapshot()
    if snapshot.active is not None:
        return VectorSource(f"platform-gen{snapshot.active.generation}", snapshot.active)
    return VectorSource("legacy", generation_service.legacy_target())


def embedding_info(source: VectorSource) -> EmbeddingInfo:
    return EmbeddingInfo(
        model=source.target.embedding_model,
        vector_size=source.target.vector_size,
        distance=settings.qdrant_distance.value,
    )


def _org_filter(organization_id: UUID) -> qm.Filter:
    return qm.Filter(
        must=[
            qm.FieldCondition(
                key="organization_id", match=qm.MatchValue(value=str(organization_id))
            )
        ]
    )


async def _points(
    client: Any,
    collection: str,
    organization_id: UUID,
    tracker: ProgressTracker,
    stats: dict[str, int],
) -> AsyncIterator[dict[str, Any]]:
    offset: Any = None
    expected = str(organization_id)
    while True:
        records, offset = await client.scroll(
            collection_name=collection,
            scroll_filter=_org_filter(organization_id),
            limit=PAGE_SIZE,
            offset=offset,
            with_payload=True,
            with_vectors=True,
        )
        kept = 0
        for record in records:
            payload = dict(record.payload or {})
            if str(payload.get("organization_id")) != expected:
                stats["foreign"] += 1  # defence in depth: never export another tenant's point
                continue
            kept += 1
            yield {"id": str(record.id), "vector": record.vector, "payload": payload}
        stats["points"] += kept
        await tracker.batch(rows=kept)
        if offset is None:
            return


def write_vectors(
    writer: ArchiveWriter,
    bridge: LoopBridge,
    client: Any | None,
    source: VectorSource,
    organization_id: UUID,
    chunk_count: int,
    tracker: ProgressTracker,
    findings: Findings,
) -> int:
    """Runs in the writer thread; returns the number of points written."""
    if client is None:
        findings.problem("vector store is not available; vectors were not exported")
        return 0
    stats = {"points": 0, "foreign": 0}
    try:
        written = writer.add_vectors(
            source.label,
            bridge.iterate(
                _points(client, source.target.collection_name, organization_id, tracker, stats)
            ),
        )
    except Exception as exc:
        if isinstance(exc, ExportCancelled):
            raise
        _logger.warning("portability.export.vectors_failed", error_type=type(exc).__name__)
        findings.problem("the vector index could not be read; vectors were not exported")
        return 0
    if stats["foreign"]:
        findings.problem(f"{stats['foreign']} vector points of another organization were skipped")
    if written != chunk_count:
        findings.note(
            f"vector points ({written}) and exported chunks ({chunk_count}) differ by "
            f"{abs(written - chunk_count)}"
        )
    return written
