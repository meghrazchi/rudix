"""Reuse the archived vectors or re-embed (decision D14, R17-06).

Vectors are reused only when the archive carries them and the target's active embedding model,
vector size and distance all match the archive's. Otherwise the apply step queues the imported
documents for re-embedding through the normal ingestion stages.
"""

from __future__ import annotations

from app.core.config import settings
from app.domains.portability.archive.manifest import EmbeddingInfo, Manifest
from app.domains.portability.services.import_.schemas import EmbeddingPlan


async def target_embedding() -> EmbeddingInfo | None:
    """The embedding configuration a new organization gets on this instance."""
    from app.domains.vector_index.services import generation_service

    snapshot = await generation_service.registry.snapshot()
    target = snapshot.active if snapshot.active is not None else generation_service.legacy_target()
    return EmbeddingInfo(
        model=target.embedding_model,
        vector_size=target.vector_size,
        distance=settings.qdrant_distance.value,
    )


def decide(
    manifest: Manifest,
    target: EmbeddingInfo | None,
    *,
    chunks: int,
    vector_points: int,
) -> EmbeddingPlan:
    archive = manifest.embedding
    if "vectors" not in manifest.features or archive is None or vector_points == 0:
        if chunks == 0:
            return EmbeddingPlan(
                decision="none", reason="The archive has no chunks.", target=target
            )
        return EmbeddingPlan(
            decision="re_embed",
            reason="The archive has no vectors, so documents are embedded again.",
            target=target,
            chunks_to_embed=chunks,
        )
    if target is None:
        return EmbeddingPlan(
            decision="re_embed",
            reason="The target embedding configuration is not available.",
            archive=archive,
            chunks_to_embed=chunks,
        )
    differing = [
        label
        for label, same in (
            ("model", archive.model == target.model),
            ("vector size", archive.vector_size == target.vector_size),
            ("distance", archive.distance == target.distance),
        )
        if not same
    ]
    if differing:
        return EmbeddingPlan(
            decision="re_embed",
            reason="The target differs in " + ", ".join(differing) + ".",
            archive=archive,
            target=target,
            chunks_to_embed=chunks,
        )
    return EmbeddingPlan(
        decision="reuse",
        reason="Model, vector size and distance match the target.",
        archive=archive,
        target=target,
        vector_points=vector_points,
    )
