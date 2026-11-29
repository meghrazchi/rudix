from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.domains.chat.services.answer_mode_service import AnswerModeService
from app.domains.chat.services.chat_values import (
    _decimal_to_float_or_none,
    _list_or_empty,
    _parse_uuid_or_none,
)
from app.domains.chat.services.graph_retrieval_service import GraphRetrievedChunk
from app.domains.chat.services.hybrid_retrieval_service import HybridCandidate
from app.domains.chat.services.query_retrieval_service import RetrievedCandidate
from app.domains.chat.services.retrieved_chunk import (
    RetrievedChunk,
    _hybrid_to_retrieved_chunk,
    _merge_retrieved_chunks,
    _to_graph_retrieved_chunk,
    _to_retrieved_chunk,
    _with_original_ranks,
)


def test_parse_uuid_or_none() -> None:
    known = uuid4()
    assert _parse_uuid_or_none(str(known)) == known
    assert _parse_uuid_or_none(known) == known
    assert _parse_uuid_or_none("nope") is None
    assert _parse_uuid_or_none(None) is None
    assert _parse_uuid_or_none(12) is None


def test_decimal_to_float_or_none() -> None:
    assert _decimal_to_float_or_none(None) is None
    assert _decimal_to_float_or_none(Decimal("1.5")) == 1.5
    assert _decimal_to_float_or_none("2") == 2.0
    assert _decimal_to_float_or_none("abc") is None
    assert _decimal_to_float_or_none(object()) is None


def test_list_or_empty() -> None:
    assert _list_or_empty(None) == []
    assert _list_or_empty((1, 2)) == [1, 2]
    assert _list_or_empty({"a": 1}) == ["a"]
    assert _list_or_empty(5) == []


def test_answer_mode_classification_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    service = AnswerModeService()
    assert service.classify(question="How do I use Rudix?").reason == "safe_guidance:onboarding"
    assert service.classify(question="What does the contract say about leave?").mode == "grounded"
    assert service.classify(question="Tell me a joke").reason == "default_grounded"
    # No guidance pattern matches: the generic how-to topic is used.
    assert service._guidance_topic("something unrelated") == "how_to_use"
    assert service._guidance_topic("where do i click for the sidebar") == "ui_help"

    def boom(question: str) -> str:
        raise RuntimeError("regex engine failed")

    monkeypatch.setattr(AnswerModeService, "_normalize", staticmethod(boom))
    failed = service.classify(question="anything")
    assert (failed.mode, failed.topic, failed.reason) == ("grounded", None, "classifier_error")


def chunk(doc: UUID, cid: UUID, **kw: object) -> RetrievedChunk:
    base: dict[str, object] = {
        "document_id": doc,
        "chunk_id": cid,
        "filename": "a.pdf",
        "page_number": None,
        "text": "short",
        "similarity_score": 0.5,
    }
    base.update(kw)
    return RetrievedChunk(**base)  # type: ignore[arg-type]


def test_candidate_converters() -> None:
    doc, cid, parent = uuid4(), uuid4(), uuid4()
    vector = _to_retrieved_chunk(
        RetrievedCandidate(
            document_id=doc,
            chunk_id=cid,
            filename="a.pdf",
            page_number=2,
            text="t",
            similarity_score=0.8,
            chunk_level=1,
            parent_chunk_id=parent,
            parent_text="parent",
            chunk_type="table",
        )
    )
    assert (vector.chunk_type, vector.chunk_level, vector.parent_text) == ("table", 1, "parent")
    assert vector.retrieval_source == "vector"
    hybrid = _hybrid_to_retrieved_chunk(
        HybridCandidate(
            document_id=doc,
            chunk_id=cid,
            filename="a.pdf",
            page_number=None,
            text="t",
            section_path=None,
            similarity_score=0.7,
            keyword_score=0.4,
            hybrid_score=0.6,
            retrieval_source="hybrid",
        )
    )
    assert (hybrid.retrieval_source, hybrid.keyword_score, hybrid.hybrid_score) == (
        "hybrid",
        0.4,
        0.6,
    )
    assert hybrid.chunk_type == "text"
    graph = _to_graph_retrieved_chunk(
        GraphRetrievedChunk(
            document_id=doc,
            chunk_id=cid,
            filename="a.pdf",
            page_number=1,
            text="t",
            similarity_score=0.5,
            graph_score=0.9,
            graph_hops=2,
        )
    )
    assert (graph.retrieval_source, graph.graph_score, graph.graph_hops) == ("graph", 0.9, 2)


def test_merge_combines_duplicates_and_keeps_order() -> None:
    doc = uuid4()
    shared, only_vector, only_graph = uuid4(), uuid4(), uuid4()
    vector = [
        chunk(doc, only_vector, text="v"),
        chunk(doc, shared, text="tiny", similarity_score=0.4, filename="", graph_hops=0),
    ]
    graph = [
        chunk(
            doc,
            shared,
            text="a much longer text",
            similarity_score=0.9,
            filename="g.pdf",
            page_number=7,
            retrieval_source="graph",
            graph_score=0.8,
            graph_hops=2,
            parent_text="graph parent",
        ),
        chunk(doc, only_graph, retrieval_source="graph", graph_score=0.3, graph_hops=1),
    ]
    merged = _merge_retrieved_chunks(vector, graph)
    assert [c.chunk_id for c in merged] == [only_vector, shared, only_graph]
    combined = merged[1]
    assert combined.retrieval_source == "merged"
    assert combined.text == "a much longer text" and combined.filename == "g.pdf"
    assert combined.similarity_score == 0.9 and combined.page_number == 7
    assert combined.graph_score == 0.8 and combined.graph_hops == 2
    assert combined.parent_text == "graph parent"
    # Hop merging: the smaller non-zero count wins, zero never hides a real hop.
    both = _merge_retrieved_chunks(
        [chunk(doc, shared, graph_hops=3)], [chunk(doc, shared, graph_hops=1)]
    )
    assert both[0].graph_hops == 1 and both[0].graph_score is None
    keep = _merge_retrieved_chunks(
        [chunk(doc, shared, graph_hops=2)], [chunk(doc, shared, graph_hops=0)]
    )
    assert keep[0].graph_hops == 2


def test_original_ranks_are_one_based() -> None:
    doc = uuid4()
    ranked = _with_original_ranks([chunk(doc, uuid4()), chunk(doc, uuid4(), rerank_score=0.3)])
    assert [c.original_rank for c in ranked] == [1, 2]
    assert ranked[1].rerank_score == 0.3
