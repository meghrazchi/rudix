"""Related-document expansion of the chat context (R14-09).

After rerank, the documents related to the top sources in the document relationship graph
can contribute chunks to the answer context. This module holds the pure planning step: it
takes the reranked chunks, the relations read for the top documents, and the candidate
chunks of the related documents (already authorized, filtered and scanned by the caller),
and decides what joins the context and in which order.

- Relations are taken successors first, then ``REFERENCES``, ``SUPERSEDES`` and
  ``VERSION_OF``, then the other types, each by the graph's relation score; one entry per
  related document.
- At most ``chunks_per_document`` chunks per related document, ``max_chunks`` in all, and
  ``max_tokens`` estimated tokens of added text.
- A top document superseded by a document that is in the context (already selected, or
  added here) is moved after its successor: the order is the other selected chunks, the
  successors' added chunks, the other added chunks, then the superseded documents' chunks.

No I/O and no document text in the result besides the chunks themselves.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.chat.services.token_count import count_tokens
from app.domains.graph.schemas.document_relation_api import reason_code
from app.domains.graph.schemas.document_relation_reads import RelatedDocument
from app.domains.graph.schemas.document_relations import DocumentRelationType

RELATED_RETRIEVAL_SOURCE = "graph_relation"
EXPANSION_PRIORITY: tuple[DocumentRelationType, ...] = (
    DocumentRelationType.REFERENCES,
    DocumentRelationType.SUPERSEDES,
    DocumentRelationType.VERSION_OF,
)


@dataclass(frozen=True)
class ExpansionLimits:
    max_chunks: int
    chunks_per_document: int
    max_tokens: int


@dataclass(frozen=True)
class RelationHit:
    """A relation read for one top (seed) document."""

    seed_document_id: str
    related: RelatedDocument


@dataclass(frozen=True)
class AddedSource:
    document_id: str
    filename: str
    related_to_document_id: str
    relation_type: str
    reason: str
    chunk_ids: tuple[str, ...]
    successor: bool


@dataclass(frozen=True)
class ExpansionPlan:
    chunks: list[RetrievedChunk]
    sources: list[AddedSource] = field(default_factory=list)
    superseded_document_ids: list[str] = field(default_factory=list)
    tokens_used: int = 0

    @property
    def added_chunk_count(self) -> int:
        return sum(len(source.chunk_ids) for source in self.sources)


def is_successor(related: RelatedDocument) -> bool:
    """The related document supersedes the seed (the seed is the end of ``SUPERSEDES``)."""
    return related.relation_type is DocumentRelationType.SUPERSEDES and related.direction == "in"


def _rank_key(hit: RelationHit) -> tuple[int, int, float]:
    related = hit.related
    tier = (
        EXPANSION_PRIORITY.index(related.relation_type)
        if related.relation_type in EXPANSION_PRIORITY
        else len(EXPANSION_PRIORITY)
    )
    return (0 if is_successor(related) else 1, tier, -related.score)


def rank_relations(hits: Sequence[RelationHit]) -> list[RelationHit]:
    """Hits in expansion order, stable for equal keys."""
    return sorted(hits, key=_rank_key)


def related_document_order(hits: Sequence[RelationHit], exclude: set[str]) -> list[str]:
    """Distinct related document ids in expansion order, without ``exclude``."""
    order: list[str] = []
    for hit in rank_relations(hits):
        doc_id = hit.related.document_id
        if doc_id not in exclude and doc_id not in order:
            order.append(doc_id)
    return order


def plan_expansion(
    *,
    selected: Sequence[RetrievedChunk],
    hits: Sequence[RelationHit],
    candidates: Mapping[str, Sequence[RetrievedChunk]],
    limits: ExpansionLimits,
) -> ExpansionPlan:
    """The expanded, re-ordered context and what was added (see the module docstring)."""
    selected_docs = {str(chunk.document_id) for chunk in selected}
    used_chunk_ids = {str(chunk.chunk_id) for chunk in selected}
    superseded: list[str] = []
    seen: set[str] = set()
    sources: list[AddedSource] = []
    successor_chunks: list[RetrievedChunk] = []
    other_chunks: list[RetrievedChunk] = []
    tokens_used = 0
    added_total = 0
    for hit in rank_relations(hits):
        related = hit.related
        doc_id = related.document_id
        successor = is_successor(related)
        if doc_id in selected_docs:
            # The successor is already in the context: only the seed moves down.
            if successor and hit.seed_document_id not in superseded:
                superseded.append(hit.seed_document_id)
            continue
        if doc_id in seen:
            continue
        seen.add(doc_id)
        picked: list[RetrievedChunk] = []
        for chunk in candidates.get(doc_id, ()):
            if added_total + len(picked) >= limits.max_chunks:
                break
            if len(picked) >= limits.chunks_per_document:
                break
            chunk_key = str(chunk.chunk_id)
            if chunk_key in used_chunk_ids:
                continue
            tokens = count_tokens(chunk.text)
            if tokens_used + tokens > limits.max_tokens:
                continue
            used_chunk_ids.add(chunk_key)
            tokens_used += tokens
            picked.append(replace(chunk, retrieval_source=RELATED_RETRIEVAL_SOURCE))
        if not picked:
            continue
        added_total += len(picked)
        sources.append(
            AddedSource(
                document_id=doc_id,
                filename=picked[0].filename,
                related_to_document_id=hit.seed_document_id,
                relation_type=related.relation_type.value,
                reason=reason_code(related.relation_type, related.direction),
                chunk_ids=tuple(str(chunk.chunk_id) for chunk in picked),
                successor=successor,
            )
        )
        if successor:
            successor_chunks.extend(picked)
            if hit.seed_document_id not in superseded:
                superseded.append(hit.seed_document_id)
        else:
            other_chunks.extend(picked)
    down = set(superseded)
    head = [chunk for chunk in selected if str(chunk.document_id) not in down]
    tail = [chunk for chunk in selected if str(chunk.document_id) in down]
    return ExpansionPlan(
        chunks=[*head, *successor_chunks, *other_chunks, *tail],
        sources=sources,
        superseded_document_ids=superseded,
        tokens_used=tokens_used,
    )
