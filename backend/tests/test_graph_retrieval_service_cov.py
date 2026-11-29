from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalService
from app.models.document import Document, DocumentChunk
from app.models.organization import Organization
from app.models.user import User


class FakeGraph:
    def __init__(
        self,
        *,
        available: bool = True,
        seeds: list[dict[str, Any]] | None = None,
        related: list[dict[str, Any]] | None = None,
        evidence: list[dict[str, Any]] | None = None,
    ) -> None:
        self.available = available
        self.seeds = seeds if seeds is not None else []
        self.related = related if related is not None else []
        self.evidence = evidence if evidence is not None else []
        self.name_queries: list[str] = []

    def is_available(self) -> bool:
        return self.available

    async def find_entities_by_name(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.name_queries.append(kwargs["name_query"])
        return self.seeds

    async def find_related_entities(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.related

    async def get_evidence_for_entities(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.evidence


def service(graph: FakeGraph) -> GraphRetrievalService:
    return GraphRetrievalService(graph_service=graph)  # type: ignore[arg-type]


async def seed_chunks(
    db: AsyncSession, texts: list[str]
) -> tuple[Organization, Document, list[DocumentChunk]]:
    org = Organization(name="G", slug=f"g-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex}",
        email=f"{uuid4().hex}@example.com",
    )
    db.add(user)
    await db.flush()
    doc = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="doc.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"k/{uuid4()}.pdf",
        status="indexed",
        checksum=uuid4().hex * 2,
    )
    db.add(doc)
    await db.flush()
    chunks = [
        DocumentChunk(
            document_id=doc.id,
            organization_id=org.id,
            page_number=1,
            chunk_index=i,
            text=text,
            token_count=5,
            embedding_model="m",
            index_version="v1",
        )
        for i, text in enumerate(texts)
    ]
    db.add_all(chunks)
    await db.flush()
    return org, doc, chunks


def ev(entity: UUID, chunk: UUID, doc: UUID, **kw: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "entity_id": str(entity),
        "chunk_id": str(chunk),
        "source_document_id": str(doc),
        "confidence": 0.9,
        "citation_text": "cited",
        "page_number": 2,
    }
    row.update(kw)
    return row


def test_extract_entity_candidates() -> None:
    extract = GraphRetrievalService._extract_entity_candidates
    got = extract('Tell me about "Annual Leave" and "  " and Annual Leave. Who is NASA?')
    assert "Annual Leave" in got
    assert "NASA" in got
    # Question stop-words alone are not entities and duplicates collapse.
    assert extract("What Is How") == []
    assert extract("!!! ???") == []
    assert len([c for c in extract('"Acme" Acme')]) == 1


def test_graph_score_bounds() -> None:
    score = GraphRetrievalService._graph_score
    assert score(confidence=2.0, hops=0) == 1.0
    assert score(confidence=-1.0, hops=0) == 0.0
    assert score(confidence=1.0, hops=1) == 0.85
    assert score(confidence=1.0, hops=10) == 0.45
    assert score(confidence=1.0, hops=-3) == 1.0


@pytest.mark.asyncio
async def test_expand_early_exits(db_session: AsyncSession) -> None:
    org_id = uuid4()

    async def run(graph: FakeGraph, question: str, enabled: bool = True):  # type: ignore[no-untyped-def]
        return await service(graph).expand(
            session=db_session,
            organization_id=org_id,
            question=question,
            allowed_document_ids=None,
            graph_enabled=enabled,
        )

    off = await run(FakeGraph(), "Acme", enabled=False)
    assert (off.graph_context_enabled, off.graph_context_reason) == (False, "disabled")
    empty = await run(FakeGraph(), "   ")
    assert empty.graph_context_reason == "empty_question" and empty.graph_context_enabled
    down = await run(FakeGraph(available=False), "Acme")
    assert down.graph_context_unavailable and down.graph_context_reason == "neo4j_unavailable"
    none = await run(FakeGraph(), "what is it")
    assert none.graph_context_reason == "no_entities_detected"
    unmatched = await run(FakeGraph(seeds=[]), "Acme")
    assert unmatched.graph_context_reason == "no_matching_entities"
    junk = await run(
        FakeGraph(
            seeds=[
                {"entity_id": None, "canonical_name": "x"},
                {"entity_id": str(uuid4()), "canonical_name": None},
                {"entity_id": "not-a-uuid", "canonical_name": "x"},
            ]
        ),
        "Acme",
    )
    assert junk.graph_context_reason == "no_matching_entities"


@pytest.mark.asyncio
async def test_expand_builds_ranked_chunks(db_session: AsyncSession) -> None:
    org, doc, chunks = await seed_chunks(db_session, ["alpha text", "beta text", "  ", "gamma"])
    seed, related, dup_related = uuid4(), uuid4(), uuid4()
    graph = FakeGraph(
        seeds=[
            {"entity_id": str(seed), "canonical_name": "Acme", "entity_type": " Org "},
            # same entity returned twice for multiple candidates collapses
            {"entity_id": str(seed), "canonical_name": "Acme"},
        ],
        related=[
            {"entity_id": None, "canonical_name": "n"},
            {"entity_id": "bad", "canonical_name": "n"},
            {"entity_id": str(seed), "canonical_name": "Acme"},  # already a seed
            {"entity_id": str(related), "canonical_name": "Rel", "entity_type": "T", "hops": 2},
            {"entity_id": str(related), "canonical_name": "Rel", "hops": 1},  # duplicate
            {"entity_id": str(dup_related), "canonical_name": "Dup"},  # hops default
        ],
        evidence=[
            {"entity_id": None, "chunk_id": str(chunks[0].id), "source_document_id": str(doc.id)},
            {"entity_id": "bad", "chunk_id": "x", "source_document_id": "y"},
            ev(seed, chunks[0].id, doc.id, confidence=0.95),
            # same chunk, higher score branch is not hit; lower score merges entity
            ev(related, chunks[0].id, doc.id, confidence=0.9, page_number=0),
            # same chunk again with a higher score replaces the text
            ev(seed, chunks[0].id, doc.id, confidence=1.0, citation_text="better"),
            ev(
                seed,
                chunks[1].id,
                doc.id,
                confidence=0.8,
                citation_text=None,
                evidence_text="from evidence",
                page_number="x",
            ),
            ev(seed, chunks[2].id, doc.id),  # chunk row text blank -> skipped
            ev(seed, chunks[3].id, doc.id, citation_text="  ", evidence_text=""),  # no text
            ev(seed, uuid4(), doc.id, confidence=0.0),  # below threshold
            ev(seed, uuid4(), uuid4()),  # document outside the allowed list
            ev(seed, uuid4(), doc.id),  # chunk row missing in DB
        ],
    )
    result = await service(graph).expand(
        session=db_session,
        organization_id=org.id,
        question='Explain "Acme"',
        allowed_document_ids=[doc.id],
        graph_enabled=True,
    )
    assert result.graph_context_used is True
    assert result.graph_seed_entity_count == 1
    assert result.graph_related_entity_count == 2
    assert result.graph_max_hops_used == settings.graph_rag_max_hops
    assert result.graph_chunk_count == len(result.chunks) == 2
    first, second = result.chunks
    assert first.chunk_id == chunks[0].id
    assert first.graph_score == 1.0
    assert first.graph_source_entity_ids == (seed, related)
    assert first.graph_source_entity_names == ("Acme", "Rel")
    assert first.graph_hops == 0
    assert first.text == "alpha text"
    assert second.chunk_id == chunks[1].id
    assert second.graph_confidence == 0.8


@pytest.mark.asyncio
async def test_expand_merges_lower_score_duplicates(db_session: AsyncSession) -> None:
    org, doc, chunks = await seed_chunks(db_session, ["alpha"])
    seed, related = uuid4(), uuid4()
    graph = FakeGraph(
        seeds=[{"entity_id": str(seed), "canonical_name": "Acme"}],
        related=[{"entity_id": str(related), "canonical_name": "Rel", "hops": 1}],
        evidence=[
            ev(seed, chunks[0].id, doc.id, confidence=0.95, page_number=None),
            ev(related, chunks[0].id, doc.id, confidence=0.9, page_number=3),
            ev(related, chunks[0].id, doc.id, confidence=0.9, page_number=3),
        ],
    )
    result = await service(graph).expand(
        session=db_session,
        organization_id=org.id,
        question="Acme",
        allowed_document_ids=None,
        graph_enabled=True,
    )
    (chunk,) = result.chunks
    assert chunk.graph_score == 0.95
    assert chunk.graph_confidence == 0.95
    assert chunk.graph_source_entity_ids == (seed, related)


@pytest.mark.asyncio
async def test_expand_no_graph_chunk_outcomes(db_session: AsyncSession) -> None:
    org, doc, chunks = await seed_chunks(db_session, ["alpha"])
    seed = uuid4()
    base: dict[str, Any] = {"seeds": [{"entity_id": str(seed), "canonical_name": "Acme"}]}

    async def run(evidence: list[dict[str, Any]], allowed: list[UUID] | None = None):  # type: ignore[no-untyped-def]
        return await service(FakeGraph(**base, evidence=evidence)).expand(
            session=db_session,
            organization_id=org.id,
            question="Acme",
            allowed_document_ids=allowed,
            graph_enabled=True,
        )

    none = await run([])
    assert none.graph_context_reason == "no_graph_chunks" and none.graph_seed_entity_count == 1
    filtered = await run([ev(seed, chunks[0].id, uuid4())], allowed=[doc.id])
    assert filtered.graph_context_reason == "no_graph_chunks"
    # Candidate exists but the chunk is not in the org/document scope in the DB.
    missing = await run([ev(seed, uuid4(), doc.id)])
    assert missing.graph_context_reason == "no_graph_chunks"
    other_org = await service(FakeGraph(**base, evidence=[ev(seed, chunks[0].id, doc.id)])).expand(
        session=db_session,
        organization_id=uuid4(),
        question="Acme",
        allowed_document_ids=None,
        graph_enabled=True,
    )
    assert other_org.graph_context_reason == "no_graph_chunks"
    assert other_org.chunks == []


@pytest.mark.asyncio
async def test_load_chunk_rows_empty_ids(db_session: AsyncSession) -> None:
    rows = await service(FakeGraph())._load_chunk_rows(
        db_session, organization_id=uuid4(), chunk_ids=[], allowed_document_ids=None
    )
    assert rows == []


@pytest.mark.asyncio
async def test_expand_all_chunk_rows_blank(db_session: AsyncSession) -> None:
    org, doc, chunks = await seed_chunks(db_session, ["   "])
    seed = uuid4()
    graph = FakeGraph(
        seeds=[{"entity_id": str(seed), "canonical_name": "Acme"}],
        evidence=[ev(seed, chunks[0].id, doc.id)],
    )
    result = await service(graph).expand(
        session=db_session,
        organization_id=org.id,
        question="Acme",
        allowed_document_ids=None,
        graph_enabled=True,
    )
    assert result.graph_context_used is False
    assert result.graph_context_reason == "no_graph_chunks"
    assert result.chunks == []
