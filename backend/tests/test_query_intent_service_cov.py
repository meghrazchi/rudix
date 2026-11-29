from __future__ import annotations

import pytest

from app.domains.chat.schemas.chat import ChatQueryRequest, SourceScopeRequest
from app.domains.chat.services import query_intent_service as qis
from app.domains.chat.services.answer_mode_service import AnswerModeResult
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalResult
from app.domains.chat.services.query_rewriting_service import QueryRewritingResult
from app.domains.chat.services.source_scope_service import ResolvedSourceScope


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Sync our Jira connector", "connector_search"),
        ("Who reports to the VP? show the org chart", "graph_entity_search"),
        ("Compare plan A vs plan B", "comparison"),
        ("Why is the export not working", "troubleshooting"),
        ("Are we GDPR compliant", "compliance"),
        ("Give me a summary of Q3", "summary"),
        ("What is the vacation rule", "policy"),
        ("Where is the lobby", "lookup"),
    ],
)
def test_infer_query_intent(question: str, intent: str) -> None:
    assert qis._infer_query_intent(question) == intent


@pytest.mark.parametrize(
    ("topic", "label"),
    [
        ("onboarding", "Onboarding"),
        ("ui_help", "UI help"),
        ("empty_state", "Empty state help"),
        ("source_scope", "Source scope guidance"),
        ("how_to_use", "How to use Rudix"),
        (None, "Product guidance"),
    ],
)
def test_guidance_label(topic: str | None, label: str) -> None:
    assert qis._guidance_label(topic) == label


def rewrite(**kw: object) -> QueryRewritingResult:
    base: dict[str, object] = {"original_query": "q", "primary_query": "rewritten q"}
    base.update(kw)
    return QueryRewritingResult(**base)  # type: ignore[arg-type]


def test_query_complexity() -> None:
    simple = qis._query_complexity(intent="lookup", query_rewrite_result=None, question="a b")
    assert simple == "simple"
    multi = rewrite(decomposition_applied=True)
    assert qis._query_complexity(intent="lookup", query_rewrite_result=multi, question="q") == (
        "multi_part"
    )
    rewritten = rewrite(rewriting_applied=True)
    assert qis._query_complexity(intent="lookup", query_rewrite_result=rewritten, question="q") == (
        "complex"
    )
    assert qis._query_complexity(intent="policy", query_rewrite_result=None, question="q") == (
        "complex"
    )
    long_question = " ".join(["word"] * 18)
    assert qis._query_complexity(
        intent="lookup", query_rewrite_result=None, question=long_question
    ) == ("complex")


def test_build_query_interpretation_record() -> None:
    guidance = qis._build_query_interpretation_record(
        question="how do I use this",
        query_rewrite_result=None,
        rewrite_preview_enabled=False,
        answer_mode_result=AnswerModeResult(mode="guidance", topic="onboarding", reason="r"),
    )
    assert guidance.intent == "product_guidance"
    assert guidance.intent_label == "Onboarding"
    assert guidance.retrieval_strategy == "original"
    assert guidance.rewritten_query_preview is None and guidance.sub_queries == []

    grounded = AnswerModeResult(mode="grounded", topic=None, reason="r")
    result = rewrite(
        strategy="decompose",
        rewriting_applied=True,
        decomposition_applied=True,
        sub_queries=["a", "b"],
    )
    shown = qis._build_query_interpretation_record(
        question="Compare plan A vs plan B",
        query_rewrite_result=result,
        rewrite_preview_enabled=True,
        answer_mode_result=grounded,
    )
    assert shown.intent == "comparison" and shown.intent_label == "Comparison"
    assert shown.complexity == "multi_part" and shown.retrieval_strategy == "decompose"
    assert shown.rewritten_query_preview == "rewritten q"
    assert shown.sub_queries == ["a", "b"]
    hidden = qis._build_query_interpretation_record(
        question="Where is the lobby",
        query_rewrite_result=result,
        rewrite_preview_enabled=False,
        answer_mode_result=grounded,
    )
    assert hidden.rewritten_query_preview is None and hidden.sub_queries == []
    assert hidden.intent_label == "Lookup"
    blank = qis._build_query_interpretation_record(
        question="Where is the lobby",
        query_rewrite_result=rewrite(primary_query="  ", rewriting_applied=True),
        rewrite_preview_enabled=True,
        answer_mode_result=grounded,
    )
    assert blank.rewritten_query_preview is None and blank.sub_queries == []
    unapplied = qis._build_query_interpretation_record(
        question="Where is the lobby",
        query_rewrite_result=rewrite(),
        rewrite_preview_enabled=True,
        answer_mode_result=grounded,
    )
    assert unapplied.rewritten_query_preview is None


def test_build_search_mode() -> None:
    used = GraphRetrievalResult(graph_context_used=True)
    unused = GraphRetrievalResult()
    assert qis._build_search_mode(hybrid_retrieval_enabled=True, graph_context_result=used) == (
        "hybrid+graph"
    )
    assert qis._build_search_mode(hybrid_retrieval_enabled=False, graph_context_result=used) == (
        "graph"
    )
    assert qis._build_search_mode(hybrid_retrieval_enabled=True, graph_context_result=unused) == (
        "hybrid"
    )
    assert qis._build_search_mode(hybrid_retrieval_enabled=False, graph_context_result=unused) == (
        "vector"
    )


def request(**kw: object) -> ChatQueryRequest:
    return ChatQueryRequest(question="q", **kw)  # type: ignore[arg-type]


def profile_scope(
    payload: ChatQueryRequest,
    *,
    graph: bool = False,
    docs: list[object] | None = None,
    label: str | None = None,
) -> str:
    return qis._build_retrieval_profile_scope(
        payload=payload,
        source_scope_result=ResolvedSourceScope(document_ids=None, label=label),
        graph_context_result=GraphRetrievalResult(graph_context_used=graph),
        document_ids=docs,  # type: ignore[arg-type]
    )


def test_build_retrieval_profile_scope() -> None:
    assert profile_scope(request(scope_mode="none")) == "none"
    assert profile_scope(request(), graph=True) == "graph"
    collections = request(source_scope=SourceScopeRequest(mode="collections"))
    assert profile_scope(collections) == "selected collection"
    for mode in ("connector_sources", "connector_items"):
        scoped = request(source_scope=SourceScopeRequest(mode=mode))  # type: ignore[arg-type]
        assert profile_scope(scoped) == "connector"
    assert profile_scope(request(source_scope=SourceScopeRequest(mode="uploaded"))) == "document"
    filtered = request(source_scope=SourceScopeRequest(provider_keys=["notion"]))
    assert profile_scope(filtered) == "document"
    assert profile_scope(request(source_scope=SourceScopeRequest()), docs=["x"]) == "document"
    assert profile_scope(request(source_scope=SourceScopeRequest())) == "all documents"
    assert profile_scope(request(), label="All sources") == "all documents"
    assert profile_scope(request()) == "all documents"


def test_build_retrieval_filters() -> None:
    scope = SourceScopeRequest(
        mode="connector_items",
        provider_keys=["a"],
        connection_ids=["c1"],
        provider_source_ids=["p1"],
        external_source_ids=["e1"],
        external_item_ids=["i1"],
        collection_ids=["col"],
        document_types=["pdf", "docx", "txt", "md"],
        sync_statuses=["active", "stale", "deleted", "revoked"],
    )
    filters = qis._build_retrieval_filters(
        payload=request(scope_mode="documents", source_scope=scope),
        source_scope_result=ResolvedSourceScope(document_ids=None, label="Label"),
        document_ids=[],  # type: ignore[list-item]
        graph_context_result=GraphRetrievalResult(graph_context_used=True),
    )
    assert filters == [
        "scope_mode=documents",
        "source_scope=connector_items",
        "collections=1",
        "providers=1",
        "connections=1",
        "provider_sources=1",
        "external_sources=1",
        "external_items=1",
    ]
    short = qis._build_retrieval_filters(
        payload=request(scope_mode="all", source_scope=SourceScopeRequest(document_types=["pdf"])),
        source_scope_result=ResolvedSourceScope(document_ids=None, label="All sources"),
        document_ids=[1, 2],  # type: ignore[list-item]
        graph_context_result=GraphRetrievalResult(graph_context_used=True),
    )
    assert short == [
        "scope_mode=all",
        "documents=2",
        "document_types=pdf",
        "graph=enabled",
        "scope=All sources",
    ]
    typed = qis._build_retrieval_filters(
        payload=request(
            source_scope=SourceScopeRequest(
                document_types=["pdf", "docx", "txt", "md"],
                sync_statuses=["active", "stale", "deleted", "revoked"],
            )
        ),
        source_scope_result=ResolvedSourceScope(document_ids=None),
        document_ids=None,
        graph_context_result=GraphRetrievalResult(),
    )
    assert typed == ["document_types=pdf, docx, txt", "sync_statuses=active, stale, deleted"]
    assert (
        qis._build_retrieval_filters(
            payload=request(),
            source_scope_result=ResolvedSourceScope(document_ids=None),
            document_ids=None,
            graph_context_result=GraphRetrievalResult(),
        )
        == []
    )
