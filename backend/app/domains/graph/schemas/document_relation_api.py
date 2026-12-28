"""Response contracts of the document relation API (R14-08).

Compact by design: identifiers, file names, relation types, scores and the few scalar
properties a relation carries. The only free text is a relation's ``anchor`` (the wording
that mentions the other document), cut to ``ANCHOR_MAX_CHARS``. Never chunk text.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domains.graph.schemas.document_relation_reads import RelatedDocument, RelationEdge
from app.domains.graph.schemas.document_relations import DocumentRelationType

ANCHOR_MAX_CHARS = 200
MAX_SHARED_ENTITIES = 10

# Stable reason codes the UI translates, by relation type and direction ("out": the queried
# document is the relation's start node).
_REASONS: dict[DocumentRelationType, tuple[str, str]] = {
    DocumentRelationType.SUPERSEDES: ("supersedes", "superseded_by"),
    DocumentRelationType.VERSION_OF: ("version_of", "has_version"),
    DocumentRelationType.DUPLICATE_OF: ("duplicate_of", "duplicate_of"),
    DocumentRelationType.NEAR_DUPLICATE_OF: ("near_duplicate", "near_duplicate"),
    DocumentRelationType.REFERENCES: ("references", "referenced_by"),
    DocumentRelationType.SIMILAR_TO: ("similar_content", "similar_content"),
    DocumentRelationType.SHARES_ENTITY: ("shares_entities", "shares_entities"),
    DocumentRelationType.CO_CITED_WITH: ("co_cited", "co_cited"),
    DocumentRelationType.AMENDS: ("amends", "amended_by"),
    DocumentRelationType.PART_OF: ("part_of", "has_part"),
    DocumentRelationType.SHARES_IDENTIFIER: ("same_number", "same_number"),
}


def reason_code(relation_type: DocumentRelationType, direction: Literal["out", "in"]) -> str:
    out, incoming = _REASONS.get(relation_type, ("related", "related"))
    return out if direction == "out" else incoming


class _ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class RelationEvidence(_ApiModel):
    """Why two documents are related: the small scalar properties of the relation."""

    anchor: str | None = None
    match: str | None = None
    page_number: int | None = None
    reviewed: bool | None = None
    similarity: float | None = None
    overlap: float | None = None
    entity_count: int | None = None
    shared_entity_ids: list[str] = Field(default_factory=list)
    count: int | None = None


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def evidence_from(properties: dict[str, Any]) -> RelationEvidence:
    anchor = properties.get("anchor")
    entities = properties.get("top_entity_ids")
    match = properties.get("match")
    return RelationEvidence(
        anchor=anchor[:ANCHOR_MAX_CHARS] if isinstance(anchor, str) and anchor else None,
        match=match if isinstance(match, str) else None,
        page_number=_integer(properties.get("page_number")),
        reviewed=True if properties.get("reviewed") is True else None,
        similarity=_number(properties.get("score")),
        overlap=_number(properties.get("overlap")),
        entity_count=_integer(properties.get("entity_count")),
        shared_entity_ids=(
            [str(e) for e in entities[:MAX_SHARED_ENTITIES]] if isinstance(entities, list) else []
        ),
        count=_integer(properties.get("count")),
    )


class DocumentRef(_ApiModel):
    document_id: str
    filename: str
    file_type: str | None = None


class RelatedDocumentItem(_ApiModel):
    document: DocumentRef
    relation_type: DocumentRelationType
    relation_id: str
    direction: Literal["out", "in"]
    reason: str
    source: str | None = None
    confidence: float
    score: float
    updated_at: str | None = None
    evidence: RelationEvidence

    @classmethod
    def build(cls, related: RelatedDocument, ref: DocumentRef) -> RelatedDocumentItem:
        return cls(
            document=ref,
            relation_type=related.relation_type,
            relation_id=related.relation_id,
            direction=related.direction,
            reason=reason_code(related.relation_type, related.direction),
            source=related.source,
            confidence=related.confidence,
            score=related.score,
            updated_at=related.updated_at,
            evidence=evidence_from(related.properties),
        )


class RelationGroup(_ApiModel):
    relation_type: DocumentRelationType
    count: int
    items: list[RelatedDocumentItem]


class RelatedDocumentsResponse(_ApiModel):
    document_id: str
    groups: list[RelationGroup]
    count: int
    limit: int
    offset: int
    has_more: bool


class GraphNode(_ApiModel):
    document: DocumentRef
    hops: int
    score: float
    is_seed: bool


class GraphEdge(_ApiModel):
    relation_type: DocumentRelationType
    relation_id: str
    from_document_id: str
    to_document_id: str
    reason: str
    source: str | None = None
    confidence: float

    @classmethod
    def build(cls, edge: RelationEdge) -> GraphEdge:
        return cls(
            relation_type=edge.relation_type,
            relation_id=edge.relation_id,
            from_document_id=edge.from_document_id,
            to_document_id=edge.to_document_id,
            reason=reason_code(edge.relation_type, "out"),
            source=edge.source,
            confidence=edge.confidence,
        )


class RelationGraphResponse(_ApiModel):
    document_id: str
    depth: int
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class RelationPathResponse(_ApiModel):
    from_document_id: str
    to_document_id: str
    found: bool
    hops: int
    documents: list[DocumentRef]
    edges: list[GraphEdge]
