"""Chat services: citation provenance, graph chunk rows, and source-scope resolution."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.chat.schemas.chat import ChatCitationResponse, SourceScopeRequest
from app.domains.chat.services import citation_enrichment as ce
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalService
from app.domains.chat.services.source_freshness_service import DocumentTrustData
from app.domains.chat.services.source_scope_service import SourceScopeService

# ---------------------------------------------------------------- citation enrichment


def _citation(**overrides: Any) -> ChatCitationResponse:
    values: dict[str, Any] = {
        "citation_id": "cit-1",
        "document_id": "doc-1",
        "chunk_id": "chunk-1",
        "filename": "handbook.pdf",
        "page_number": 4,
        "score": 0.9,
        "similarity_score": 0.8,
        "rerank_score": 0.7,
        "rerank_rank": 2,
        "text_snippet": "snippet",
        "start_offset": 3,
        "end_offset": 10,
        "conflict_status": "neutral",
    }
    values.update(overrides)
    return ChatCitationResponse(**values)


def _provenance() -> SimpleNamespace:
    return SimpleNamespace(
        provider_key="confluence",
        provider_label="Confluence",
        source_title="Leave policy",
        source_key="PAGE-7",
        source_section="Annual leave",
        source_deep_link="https://wiki.example.test/PAGE-7",
        source_last_synced_at=datetime(2026, 1, 2, tzinfo=UTC),
        source_trust_status="trusted",
        source_acl_snapshot={"visibility": "org_wide"},
    )


def test_provenance_is_copied_onto_the_citation_without_touching_the_evidence() -> None:
    original = _citation()
    enriched = ce._with_provenance(original, _provenance())

    assert enriched.source_provider == "confluence"
    assert enriched.source_provider_label == "Confluence"
    assert enriched.source_title == "Leave policy"
    assert enriched.source_key == "PAGE-7"
    assert enriched.source_section == "Annual leave"
    assert enriched.source_deep_link == "https://wiki.example.test/PAGE-7"
    assert enriched.source_last_synced_at == datetime(2026, 1, 2, tzinfo=UTC)
    assert enriched.source_trust_status == "trusted"
    assert enriched.source_acl_snapshot == {"visibility": "org_wide"}
    for name in (
        "citation_id",
        "document_id",
        "chunk_id",
        "filename",
        "page_number",
        "score",
        "similarity_score",
        "rerank_score",
        "rerank_rank",
        "text_snippet",
        "start_offset",
        "end_offset",
        "conflict_status",
    ):
        assert getattr(enriched, name) == getattr(original, name), name
    assert original.source_provider is None


def test_provenance_keeps_retrieval_ranks() -> None:
    enriched = ce._with_provenance(_citation(original_rank=3, final_rank=1), _provenance())
    assert (enriched.original_rank, enriched.final_rank) == (3, 1)


def test_table_metadata_keeps_freshness_warnings() -> None:
    fresh = _citation(freshness_state="deprecated", doc_deprecated_warning=True)
    enriched = ce._with_table_metadata(fresh, {"chunk-1": {"headers": ["a"]}})
    assert enriched.is_table_chunk is True
    assert (enriched.freshness_state, enriched.doc_deprecated_warning) == ("deprecated", True)


@pytest.mark.parametrize(
    "enrich",
    [
        lambda c: ce._with_freshness(
            c,
            {"doc-1": DocumentTrustData(document_id=uuid4(), trust_status="verified")},
            frozenset(),
        ),
        lambda c: ce._with_provenance(c, _provenance()),
        lambda c: ce._with_table_metadata(c, {"chunk-1": {"headers": ["a"]}}),
        lambda c: ce._with_ocr_quality(c, {"doc-1": "good"}),
        lambda c: ce._with_conflict_status(
            c,
            SimpleNamespace(
                applied=True,
                conflict_detected=True,
                preferred_document_ids=["doc-1"],
                conflicting_document_ids=[],
            ),
        ),
        lambda c: ce._with_extraction_quality(c, {"doc-1": ("digital", 0.9, "indexed")}),
    ],
)
def test_every_enricher_keeps_the_fields_it_does_not_own(enrich: Any) -> None:
    original = _citation(
        original_rank=3,
        final_rank=1,
        doc_quality_state="draft",
        doc_draft_warning=True,
    )
    enriched = enrich(original)

    assert (enriched.original_rank, enriched.final_rank) == (3, 1)
    assert enriched.text_snippet == "snippet"
    if enriched.doc_trust_status is None:  # only _with_freshness owns the draft fields
        assert (enriched.doc_quality_state, enriched.doc_draft_warning) == ("draft", True)


# ---------------------------------------------------------------------- graph chunks


class _Graph:
    def __init__(self, *, entity_id: str, evidence: list[dict[str, Any]]) -> None:
        self.entity_id = entity_id
        self.evidence = evidence

    def is_available(self) -> bool:
        return True

    async def find_entities_by_name(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"entity_id": self.entity_id, "canonical_name": "Acme Corp"}]

    async def find_related_entities(self, **kwargs: Any) -> list[dict[str, Any]]:
        return []

    async def get_evidence_for_entities(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.evidence


async def test_graph_expansion_ignores_chunk_rows_the_evidence_did_not_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "graph_rag_confidence_threshold", 0.1)
    entity_id, chunk_id, document_id = uuid4(), uuid4(), uuid4()
    graph = _Graph(
        entity_id=str(entity_id),
        evidence=[
            {
                "entity_id": str(entity_id),
                "chunk_id": str(chunk_id),
                "source_document_id": str(document_id),
                "confidence": 0.9,
                "citation_text": "Acme Corp signed",
            }
        ],
    )
    service = GraphRetrievalService(graph_service=graph)  # type: ignore[arg-type]

    def _row(row_id: Any, text: str) -> SimpleNamespace:
        return SimpleNamespace(id=row_id, document_id=document_id, page_number=2, text=text)

    async def load_rows(session: Any, **kwargs: Any) -> list[tuple[Any, str]]:
        assert kwargs["chunk_ids"] == [chunk_id]
        stray = _row(uuid4(), "unrequested text")
        return [(stray, "other.pdf"), (_row(chunk_id, "body"), "a.pdf")]

    monkeypatch.setattr(service, "_load_chunk_rows", load_rows)
    result = await service.expand(
        session=None,  # type: ignore[arg-type]
        organization_id=uuid4(),
        question="What did Acme Corp sign?",
        allowed_document_ids=None,
        graph_enabled=True,
    )

    assert result.graph_context_used is True
    assert result.graph_chunk_count == 1
    [chunk] = result.chunks
    assert (chunk.chunk_id, chunk.text, chunk.filename) == (chunk_id, "body", "a.pdf")


# ---------------------------------------------------------------------- source scope


async def test_unscoped_resolver_result_falls_back_to_the_explicit_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = SourceScopeService()

    async def no_scope(session: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(service, "_document_ids_for_scope", no_scope)
    first, second = uuid4(), uuid4()
    common: dict[str, Any] = {
        "organization_id": uuid4(),
        "user_id": uuid4(),
        "user_roles": ["member"],
        "source_scope": SourceScopeRequest(document_types=["pdf"]),
    }

    resolved = await service.resolve_document_ids(
        None,  # type: ignore[arg-type]
        explicit_document_ids=[first, second, first],
        **common,
    )
    assert resolved.document_ids == [first, second]
    assert resolved.label is None

    empty = await service.resolve_document_ids(None, **common)  # type: ignore[arg-type]
    assert empty.document_ids is None


async def test_provider_source_filter_is_applied_in_all_mode(db_session: AsyncSession) -> None:
    resolved = await SourceScopeService().resolve_document_ids(
        db_session,
        organization_id=uuid4(),
        user_id=uuid4(),
        user_roles=["member"],
        source_scope=SourceScopeRequest(provider_source_ids=["no-such-source"]),
    )
    assert resolved.document_ids == []
