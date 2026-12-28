"""The measured runs of the token accounting: chat questions, one agent run, one document."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, replace
from typing import Any
from uuid import UUID, uuid5

import pytest
from agent_tool_loop_support import principal as agent_principal
from chat_golden_support import GoldenWorld, ask_http_direct
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import FakeQdrantClient, FakeQdrantResult, _FakeEmbeddingProvider
from token_accounting_support import (
    CorpusChunk,
    CountingProvider,
    Plan,
    Responder,
    chat_responder,
    corpus,
    corpus_chunk,
    plan_settings,
)

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.agents.schemas import AgentRuntimeMode, AgentRuntimeRequest, ToolCall
from app.domains.agents.services import AgentRuntime, ToolRegistry
from app.domains.agents.services.tool_loop_answer import ToolLoopFinalAnswer
from app.domains.agents.services.tool_registry import build_default_tool_specs
from app.domains.ai.providers.factory import default_provider_factory
from app.domains.ai.providers.protocols import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ProviderToolCall,
)
from app.domains.chat.services.confidence_service import (
    ConfidenceChunkSignal,
    ConfidenceExplanation,
    ConfidenceService,
)
from app.domains.chat.services.grounded_generation import GroundedAnswerGenerator
from app.domains.chat.services.llm_service import LLMService
from app.domains.chat.services.rerank_output_cap import OutputCapMemory
from app.domains.graph.services.entity_extraction_service import EntityExtractionService
from app.domains.graph.services.extraction_routing import default_extraction_route
from app.domains.graph.services.relation_extraction_service import RelationExtractionService
from app.interfaces.http import chat as chat_api
from app.models.document import Document, DocumentChunk
from app.workers.ingestion.graph import combined_arguments

_NAMESPACE = UUID("0b9f6b1e-6f0c-4c58-9f0a-3d1f3a3f5c11")
QUESTIONS = (
    "How many days does the travel policy give each employee?",
    "Compare the approval limits of the procurement policy with those of the travel policy and "
    "explain which exceptions apply to contractors.",
    "Who reviews exceptions to the security policy, and how often?",
)


def _uuid(name: str) -> UUID:
    return uuid5(_NAMESPACE, name)


def document_id(document: int) -> UUID:
    return _uuid(f"document:{document}")


def chunk_id(chunk: CorpusChunk) -> UUID:
    return _uuid(f"chunk:{chunk.document}:{chunk.index}")


async def seed_corpus(
    db: AsyncSession, organization_id: UUID, user_id: UUID, chunks: list[CorpusChunk]
) -> None:
    for document in sorted({chunk.document for chunk in chunks}):
        db.add(
            Document(
                id=document_id(document),
                organization_id=organization_id,
                uploaded_by_user_id=user_id,
                filename=f"policy-{document}.pdf",
                file_type="pdf",
                storage_bucket="documents",
                storage_object_key=f"seed/{document}.pdf",
                status="indexed",
            )
        )
    await db.flush()
    for chunk in chunks:
        db.add(
            DocumentChunk(
                id=chunk_id(chunk),
                document_id=document_id(chunk.document),
                page_number=chunk.index + 1,
                chunk_index=chunk.index,
                text=chunk.text,
                token_count=700,
                embedding_model=settings.openai_embedding_model,
                index_version=settings.document_index_version,
            )
        )
    await db.commit()


def search_results(organization_id: UUID, *, parents: bool) -> list[FakeQdrantResult]:
    """All chunks, best first. ``parents``: chunks are children that share one parent section
    per document half (hierarchical chunking)."""
    results = []
    for rank, chunk in enumerate(corpus()):
        payload: dict[str, object] = {
            "organization_id": str(organization_id),
            "document_id": str(document_id(chunk.document)),
            "chunk_id": str(chunk_id(chunk)),
            "filename": f"policy-{chunk.document}.pdf",
            "page_number": chunk.index + 1,
            "text": chunk.text,
        }
        if parents:
            payload["text"] = "\n".join(chunk.text.splitlines()[:9])
            payload["chunk_level"] = 1
            payload["parent_chunk_id"] = str(_uuid(f"parent:{chunk.document}:{chunk.index // 2}"))
            payload["parent_text"] = corpus_chunk(chunk.document, chunk.index // 2 * 2).text
        results.append(FakeQdrantResult(score=0.92 - rank * 0.01, payload=payload))
    return results


async def run_chat(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    world: GoldenWorld,
    plan: Plan,
    *,
    respond: Responder = chat_responder,
    expected_answer: str | None = None,
) -> dict[str, Any]:
    """Ask every question once through ``query_chat``, each in a new chat session."""
    provider = CountingProvider(respond)
    extra = dict(plan.settings)
    parents = bool(extra.pop("hierarchical_chunks", False))
    qdrant_module.qdrant_client = FakeQdrantClient(
        search_results(world.organization.id, parents=parents)
    )
    with plan_settings(monkeypatch, Plan(plan.name, extra)):
        default_provider_factory._chat_providers.clear()
        for key in (settings.llm_default_provider, settings.rerank_default_provider):
            default_provider_factory._chat_providers[key] = provider
        monkeypatch.setattr(chat_api._llm_service, "_provider", provider)
        monkeypatch.setattr(
            chat_api._query_retrieval_service, "_embedding_provider", _FakeEmbeddingProvider()
        )
        # A cut that an earlier plan met must not save this one its rerank calls.
        monkeypatch.setattr(chat_api._rerank_service, "_output_cap_memory", OutputCapMemory())
        for question in QUESTIONS:
            world.payload = {"question": question}
            outcome = await ask_http_direct(db, world)
            assert outcome["status_code"] == 200, outcome
            assert outcome["response"]["not_found"] is False
            assert outcome["response"]["citations"]
            assert expected_answer in (None, outcome["response"]["answer"])
    return provider.report()


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


def _explanation(chunks: list[CorpusChunk]) -> ConfidenceExplanation:
    signals = [
        ConfidenceChunkSignal(similarity_score=0.91 - index * 0.01, rerank_score=None)
        for index, _ in enumerate(chunks)
    ]
    return (
        ConfidenceService()
        .score(
            chunks=signals,
            citation_count=len(chunks),
            citation_validation_score=1.0,
            not_found_signal=False,
        )
        .explanation
    )


def _grounded_output(chunks: list[CorpusChunk]) -> dict[str, Any]:
    """The shape ``DocumentIntelligenceToolService.answer_from_context`` returns."""
    return {
        "response": chunks[0].text.splitlines()[0],
        "not_found": False,
        "citations": [
            {
                "document_id": str(document_id(chunk.document)),
                "chunk_id": str(chunk_id(chunk)),
                "filename": f"policy-{chunk.document}.pdf",
                "page_number": chunk.index + 1,
                "score": 0.91,
                "similarity_score": 0.91,
                "rerank_score": None,
                "rerank_rank": None,
                "snippet": chunk.text[:240],
            }
            for chunk in chunks
        ],
        "confidence": {
            "score": 0.82,
            "category": "high",
            "explanation": asdict(_explanation(chunks)),
        },
        "debug": {
            "retrieval_count": 20,
            "selected_count": 5,
            "rerank_applied": False,
            "embedding_model": "text-embedding-3-small",
            "llm_model": "gpt-4.1-mini",
            "provider_key": "openai",
            "provider_type": "openai",
            "citation_validation_score": 1.0,
            "citation_fallback_used": False,
            "usage": {
                "embedding_prompt_tokens": 12,
                "llm_prompt_tokens": 4200,
                "llm_completion_tokens": 160,
                "rerank_prompt_tokens": 0,
                "rerank_completion_tokens": 0,
                "rerank_total_tokens": 0,
                "rerank_cost_usd": 0.0,
                "total_tokens": 4372,
                "embedding_cost_usd": 0.0,
                "llm_cost_usd": 0.002,
                "total_cost_usd": 0.002,
            },
            "latency_ms_total": 1800,
        },
    }


def _listed_document(document: int) -> dict[str, Any]:
    return {
        "document_id": str(document_id(document)),
        "filename": f"policy-{document}.pdf",
        "file_type": "pdf",
        "status": "indexed",
        "page_count": 4,
        "chunk_count": 4,
        "error_message": None,
        "error_details": None,
        "created_at": "2026-01-01T09:00:00+00:00",
        "updated_at": "2026-01-01T09:00:00+00:00",
    }


def _tool_output(call: ToolCall) -> dict[str, Any]:
    chunks = corpus()
    if call.tool_name == "search_documents":
        return {
            "query": call.arguments.get("query"),
            "status": None,
            "sort_by": "updated_at",
            "sort_order": "desc",
            "limit": 20,
            "offset": 0,
            "total": 5,
            "has_more": False,
            "next_offset": None,
            "items": [_listed_document(document) for document in range(5)],
        }
    if call.tool_name == "read_chunks":
        wanted = [c for c in chunks if str(chunk_id(c)) in call.arguments["chunk_ids"]]
        return {
            "token_cap": settings.agent_read_chunks_max_tokens,
            "items": [
                {
                    "chunk_id": str(chunk_id(c)),
                    "document_id": str(document_id(c.document)),
                    "filename": f"policy-{c.document}.pdf",
                    "page_number": c.index + 1,
                    "chunk_index": c.index,
                    "passage": c.text,
                    "truncated": False,
                }
                for c in wanted
            ],
            "deferred_chunk_ids": [],
            "unavailable_chunk_ids": [],
        }
    first = 0 if "travel" in str(call.arguments["question"]) else 12
    return _grounded_output(chunks[first : first + 4])


def _agent_script() -> list[tuple[str, dict[str, Any]]]:
    chunks = corpus()
    return [
        ("search_documents", {"query": "policy"}),
        ("answer_from_context", {"question": "What are the travel approval limits?"}),
        ("answer_from_context", {"question": "What are the procurement approval limits?"}),
        ("read_chunks", {"chunk_ids": [str(chunk_id(chunks[2]))]}),
        ("read_chunks", {"chunk_ids": [str(chunk_id(chunks[14]))]}),
        ("answer_from_context", {"question": "Which travel exceptions apply to contractors?"}),
    ]


class _AgentProvider(CountingProvider):
    """Plays the tool script, then stops; answer calls get a canned grounded answer."""

    step = 0

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        response = await super().complete(request)
        if not request.tools:
            return response
        script = _agent_script()
        if self.step >= len(script):
            return response
        name, arguments = script[self.step]
        self.step += 1
        call = ProviderToolCall(id=f"call-{self.step}", name=name, arguments=json.dumps(arguments))
        return replace(response, tool_calls=(call,))


def _agent_responder(kind: str, request: ChatCompletionRequest) -> str:
    return "I have the evidence." if kind == "agent" else chat_responder(kind, request)


async def run_agent(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    plan: Plan,
    *,
    organization_id: UUID,
    user_id: UUID,
) -> dict[str, Any]:
    provider = _AgentProvider(_agent_responder)
    registry = ToolRegistry(specs=build_default_tool_specs())

    async def handle(call: ToolCall, _principal: object) -> dict[str, Any]:
        return _tool_output(call)

    for name in ("search_documents", "answer_from_context", "read_chunks"):
        registry.register_handler(tool_name=name, handler=handle)
    llm = LLMService()
    llm._provider = provider
    runtime = AgentRuntime(
        registry=registry,
        tool_loop_provider_factory=provider.factory,
        tool_loop_final_answer=ToolLoopFinalAnswer(
            generator=GroundedAnswerGenerator(llm_service=llm)
        ),
    )
    with plan_settings(monkeypatch, plan):
        default_provider_factory._chat_providers.clear()
        default_provider_factory._chat_providers[settings.llm_default_provider] = provider
        result = await runtime.execute(
            session=db,
            principal=agent_principal(user_id, organization_id),
            request=AgentRuntimeRequest(
                objective="Compare the travel and procurement approval limits",
                question=QUESTIONS[1],
                mode=AgentRuntimeMode.answer,
            ),
            request_id=None,
        )
    assert result.outcome is not None and not result.outcome.not_found, result
    return provider.report()


# ---------------------------------------------------------------------------
# Graph extraction
# ---------------------------------------------------------------------------

GRAPH_CHUNKS = 20


def _graph_responder(kind: str, request: ChatCompletionRequest) -> str:
    """Two entities in every other chunk and one in the rest; one relation per pair."""
    indexes = [int(match) for match in re.findall(r"\[CHUNK (\d+)\]", request.prompt)]
    entities = [
        {
            "type": "policy" if part == 0 else "process",
            "name": f"Policy {index}-{part}",
            "original_name": f"Policy {index}-{part}",
            "aliases": [],
            "language": "en",
            "confidence": 0.9,
            "evidence_span": "Requests reach the responsible manager within the working days.",
            "source_chunk_index": index,
        }
        for index in indexes
        for part in range(2 if index % 2 == 0 else 1)
    ]
    relations = [
        {
            "from_entity_name": f"Policy {index}-0",
            "to_entity_name": f"Policy {index}-1",
            "rel_type": "RELATES_TO",
            "confidence": 0.9,
            "evidence_span": "Requests reach the responsible manager within the working days.",
            "source_chunk_index": index,
        }
        for index in indexes
        if index % 2 == 0
    ]
    payload: dict[str, Any] = {}
    if kind != "graph_relations":
        payload["entities"] = entities
    if kind != "graph_entities":
        payload["relations"] = relations
    return json.dumps(payload)


async def run_graph(monkeypatch: pytest.MonkeyPatch, plan: Plan) -> dict[str, Any]:
    """Extract one 20-chunk document."""
    provider = CountingProvider(_graph_responder)
    route = default_extraction_route(provider)
    organization_id = str(_uuid("organization"))
    chunks = [(index, chunk.text) for index, chunk in enumerate(corpus()[:GRAPH_CHUNKS])]
    relations_on = {"feature_enable_relation_extraction": True, **plan.settings}
    with plan_settings(monkeypatch, Plan(plan.name, relations_on)):
        entities = await EntityExtractionService().extract_from_chunks(
            chunks=chunks,
            organization_id=organization_id,
            route=route,
            **combined_arguments(),
        )
        names: dict[int, list[str]] = {}
        for item in entities.entities:
            names.setdefault(item.source_chunk_index, []).append(item.name)
        ids = {item.name.lower(): item.entity_id for item in entities.entities}
        if entities.combined_relations is not None:
            relations = RelationExtractionService().resolve_combined(
                entities.combined_relations,
                entity_name_to_id=ids,
                organization_id=organization_id,
            )
        else:
            relations = await RelationExtractionService().extract_from_chunks(
                chunks=chunks,
                entity_name_to_id=ids,
                entity_names_by_chunk=names,
                organization_id=organization_id,
                route=route,
            )
        assert len(entities.entities) == 30
        assert len(relations.relations) == 10
    return provider.report()
