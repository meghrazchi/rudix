"""Read models of the document relationship graph (R14-07).

Results carry identifiers, relation types, scores and the small scalar properties a relation
holds (anchor, match kind, overlap, shared entity ids); never document text or titles, which
the caller resolves from Postgres. ``DOCUMENT_TO_DOCUMENT_TYPES`` is what the reads traverse:
the relations with a ``Document`` at both ends.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.domains.graph.schemas.document_relations import (
    RELATION_ENDPOINTS,
    DocumentRelationType,
)

DOCUMENT_TO_DOCUMENT_TYPES: tuple[DocumentRelationType, ...] = tuple(
    t for t in DocumentRelationType if RELATION_ENDPOINTS[t] == ("Document", "Document")
)

# Weight of a relation type in the related-documents score (type weight x confidence x
# recency). Explicit lineage and references rank above derived similarity.
RELATION_TYPE_WEIGHTS: dict[DocumentRelationType, float] = {
    DocumentRelationType.SUPERSEDES: 1.0,
    DocumentRelationType.VERSION_OF: 1.0,
    DocumentRelationType.DUPLICATE_OF: 0.9,
    DocumentRelationType.REFERENCES: 0.9,
    DocumentRelationType.AMENDS: 1.0,
    DocumentRelationType.PART_OF: 0.9,
    DocumentRelationType.NEAR_DUPLICATE_OF: 0.8,
    DocumentRelationType.SHARES_IDENTIFIER: 0.8,
    DocumentRelationType.SIMILAR_TO: 0.7,
    DocumentRelationType.SHARES_ENTITY: 0.6,
    DocumentRelationType.CO_CITED_WITH: 0.6,
}

MAX_PATH_HOPS = 3
MAX_NEIGHBOURHOOD_DEPTH = 2
MAX_NEIGHBOURHOOD_SEEDS = 50


class _ReadModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class RelatedDocument(_ReadModel):
    """One relation from the queried document to another readable document."""

    document_id: str
    relation_type: DocumentRelationType
    relation_id: str
    # ``out`` when the queried document is the relation's start node.
    direction: Literal["out", "in"]
    source: str | None = None
    confidence: float
    score: float
    updated_at: str | None = None
    properties: dict[str, Any] = {}


class RelationEdge(_ReadModel):
    relation_type: DocumentRelationType
    relation_id: str
    from_document_id: str
    to_document_id: str
    source: str | None = None
    confidence: float


class RelationPath(_ReadModel):
    """Shortest path between two documents; every document on it is readable."""

    document_ids: list[str]
    relations: list[RelationEdge]

    @property
    def hops(self) -> int:
        return len(self.relations)


class NeighbourhoodNode(_ReadModel):
    document_id: str
    hops: int
    score: float


class DocumentNeighbourhood(_ReadModel):
    """Documents reached from the seeds, and the relations among seeds and nodes."""

    seed_document_ids: list[str]
    nodes: list[NeighbourhoodNode]
    edges: list[RelationEdge]
