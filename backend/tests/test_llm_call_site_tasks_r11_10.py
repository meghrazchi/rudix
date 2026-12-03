"""Each auxiliary model call site emits exactly one trace with its task (1.1.0, R11-10).

Every service runs on a routed provider factory with fake SDK clients, so the trace comes from
the real provider layer (``ResilientChatProvider`` for chat, the traced embedding adapter for
embeddings). Organization A has its own key and organization B does not: each call is traced
once, with the call site's task and the key source of the organization it ran for.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from test_provider_routing_r11_07 import ORG_A, ORG_B, FakeChat, FakeResolver, FakeStreamingChat

from app.core.config import settings
from app.core.llm_call_tracing import LLMCallTrace
from app.db.tenant_context import tenant_context_scope
from app.domains.ai.providers import call_tracing
from app.domains.ai.providers import factory as factory_module
from app.domains.ai.providers.client_cache import OrgProviderClients
from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.openai.adapter import OpenAIEmbeddingProvider

pytestmark = pytest.mark.asyncio

CallSite = Callable[[ProviderFactory, UUID], Awaitable[Any]]


def _embedding_client() -> Any:
    async def create(*, model: str, input: list[str]) -> Any:
        return SimpleNamespace(
            data=[SimpleNamespace(index=i, embedding=[1.0]) for i, _ in enumerate(input)],
            model=model,
            usage=SimpleNamespace(prompt_tokens=3, total_tokens=3),
        )

    return SimpleNamespace(embeddings=SimpleNamespace(create=create))


@pytest.fixture
def traces(monkeypatch: pytest.MonkeyPatch) -> list[LLMCallTrace]:
    recorded: list[LLMCallTrace] = []
    monkeypatch.setattr(call_tracing, "trace_llm_call", recorded.append)
    return recorded


@pytest.fixture
def routed(monkeypatch: pytest.MonkeyPatch) -> ProviderFactory:
    """A routed factory (organization A has a key) installed as the default factory."""
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")

    def build(
        factory: ProviderFactory, provider: str, api_key: str, base_url: str | None = None
    ) -> OrgProviderClients:
        return OrgProviderClients(
            chat=FakeStreamingChat(api_key),
            embedding=OpenAIEmbeddingProvider(client=_embedding_client(), model_name="emb"),
        )

    monkeypatch.setattr("app.domains.ai.providers.factory.build_org_clients", build)
    factory = ProviderFactory()
    resolver = FakeResolver()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    factory.resolver = resolver
    factory._chat_providers["openai"] = FakeChat("platform")
    factory._embedding_providers["openai"] = OpenAIEmbeddingProvider(
        client=_embedding_client(), model_name="emb"
    )
    monkeypatch.setattr(factory_module, "default_provider_factory", factory)
    from app.domains.graph.services import relation_extraction_service
    from app.interfaces.http import model_provider_diagnostics

    monkeypatch.setattr(relation_extraction_service, "default_provider_factory", factory)
    monkeypatch.setattr(model_provider_diagnostics, "default_provider_factory", factory)
    return factory


# --- the call sites -------------------------------------------------------------------------


async def _query_rewrite(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.chat.services.query_rewriting_service import QueryRewritingService

    await QueryRewritingService().rewrite("what changed in the policy?")


async def _answer_verification(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.chat.services.grounded_answer_verifier import (
        GroundedAnswerVerifier,
        VerifierChunk,
    )

    await GroundedAnswerVerifier().verify(
        answer="an answer", chunks=[VerifierChunk(chunk_id="c1", text="evidence")]
    )


async def _answer_refinement(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.chat.services.answer_refiner_service import AnswerRefinerService

    await AnswerRefinerService().refine(
        draft_answer="a draft", critic_instruction="tighten", citation_snippets=["evidence"]
    )


async def _conflict_detection(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.chat.services.conflict_detection_service import (
        ConflictDetectionChunk,
        ConflictDetectionService,
    )

    await ConflictDetectionService().detect(
        chunks=[
            ConflictDetectionChunk(chunk_id="c1", document_id="d1", text="one"),
            ConflictDetectionChunk(chunk_id="c2", document_id="d2", text="two"),
        ],
        min_source_docs=2,
    )


async def _query_embedding(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.chat.services.query_retrieval_service import QueryRetrievalService

    service = QueryRetrievalService(
        embedding_model="emb",
        vector_size=1,
        embedding_provider=factory.get_embedding_provider(),
    )
    await service.embed_query(question="q", embedding_model="emb", vector_size=1)


async def _entity_extraction(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.graph.services.entity_extraction_service import EntityExtractionService

    await EntityExtractionService(max_retries=0).extract_from_chunks(
        chunks=[(0, "Acme hired Ada.")], organization_id=str(org)
    )


async def _relation_extraction(factory: ProviderFactory, org: UUID) -> None:
    from app.domains.graph.services.relation_extraction_service import RelationExtractionService

    await RelationExtractionService(max_retries=0).extract_from_chunks(
        chunks=[(0, "Acme hired Ada.")],
        entity_name_to_id={"acme": UUID(int=1), "ada": UUID(int=2)},
        entity_names_by_chunk={0: ["acme", "ada"]},
        organization_id=str(org),
    )


def _diagnostics(provider_key: str) -> CallSite:
    async def probe(factory: ProviderFactory, org: UUID) -> None:
        from app.interfaces.http.model_provider_diagnostics import (
            TestProviderRequest,
            test_provider_connection,
        )

        class Session:
            async def commit(self) -> None:
                return None

        response = await test_provider_connection(
            payload=TestProviderRequest(provider_key=provider_key),  # type: ignore[arg-type]
            request=SimpleNamespace(  # type: ignore[arg-type]
                state=SimpleNamespace(request_id="req-1"), headers={}
            ),
            principal=SimpleNamespace(organization_id=None, user_id=None),  # type: ignore[arg-type]
            __=None,
            db_session=Session(),  # type: ignore[arg-type]
        )
        assert response.status == "ok"

    return probe


CALL_SITES: list[tuple[str, CallSite, str, str]] = [
    ("query_rewrite", _query_rewrite, "chat", "query_rewrite"),
    ("answer_verification", _answer_verification, "chat", "answer_verification"),
    ("answer_refinement", _answer_refinement, "chat", "answer_refinement"),
    ("conflict_detection", _conflict_detection, "chat", "conflict_detection"),
    ("query_embedding", _query_embedding, "embedding", "query_embedding"),
    ("entity_extraction", _entity_extraction, "chat", "graph_extraction"),
    ("relation_extraction", _relation_extraction, "chat", "graph_extraction"),
    ("diagnostics_chat", _diagnostics("chat"), "chat", "diagnostics"),
    ("diagnostics_embeddings", _diagnostics("embeddings"), "embedding", "diagnostics"),
]


@pytest.mark.isolation
@pytest.mark.parametrize(
    ("org", "credential_source"),
    [(ORG_A, "organization"), (ORG_B, "platform")],
    ids=["org-key", "platform-key"],
)
@pytest.mark.parametrize(
    ("call_site", "operation", "task_type"),
    [pytest.param(site, op, task, id=name) for name, site, op, task in CALL_SITES],
)
async def test_call_site_emits_one_trace_with_its_task(
    routed: ProviderFactory,
    traces: list[LLMCallTrace],
    call_site: CallSite,
    operation: str,
    task_type: str,
    org: UUID,
    credential_source: str,
) -> None:
    with tenant_context_scope(org):
        await call_site(routed, org)
    assert [
        (t.operation, t.task_type, t.organization_id, t.credential_source, t.error_code)
        for t in traces
    ] == [(operation, task_type, str(org), credential_source, None)]


# --- warming the trace target never strands a breaker probe ---------------------------------


@pytest.mark.parametrize("streaming", [False, True], ids=["complete", "stream"])
async def test_cancelled_warm_takes_no_half_open_probe(
    monkeypatch: pytest.MonkeyPatch, streaming: bool
) -> None:
    from app.domains.ai.providers import resilience
    from app.domains.ai.providers.protocols import ChatCompletionRequest
    from app.domains.ai.providers.resilience import (
        BreakerRegistry,
        BreakerState,
        ResilientChatProvider,
    )

    monkeypatch.setattr(settings, "llm_breaker_enabled", True)
    monkeypatch.setattr(settings, "llm_breaker_half_open_probes", 1)

    async def cancelled_warm(organization_id: str | None) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(resilience, "prepare_call_tracing", cancelled_warm)
    registry = BreakerRegistry()
    provider = ResilientChatProvider(FakeStreamingChat("k"), "openai", registry=registry)
    breaker = registry.get("openai", "gpt-x")
    breaker.state = BreakerState.open
    breaker.opened_at = -1e9  # the open period is over: the next call is a probe
    request = ChatCompletionRequest(prompt="p", model="gpt-x")
    with pytest.raises(asyncio.CancelledError):
        if streaming:
            async for _ in provider.stream(request):
                pass
        else:
            await provider.complete(request)
    assert breaker.probes_in_flight == 0
    assert breaker.state == BreakerState.open
