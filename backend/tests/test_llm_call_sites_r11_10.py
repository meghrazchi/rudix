"""Every model call emits one trace with its credential source (1.1.0, R11-10).

Chat calls are traced by the resilience wrapper (platform key, organization key, streams,
errors, early close); embeddings by the adapters (platform and organization keys). Callers
name the task (rerank, evaluation judge, document embedding, agent tool) and the answer
generator costs its calls at the profile's rates. A cross-organization test proves a call
for organization A is traced against A with A's key source, never B's.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from test_provider_routing_r11_07 import (
    ORG_A,
    ORG_B,
    FakeChat,
    FakeResolver,
    FakeStreamingChat,
)

from app.core.config import settings
from app.core.llm_call_context import (
    credential_source_scope,
    current_llm_scope,
    llm_task,
    llm_usage_ledger,
)
from app.core.llm_call_tracing import LLMCallTrace
from app.db.tenant_context import tenant_context_scope
from app.domains.ai.profile.schemas import ProfileSource, ResolvedTaskProfile, TaskType
from app.domains.ai.providers import call_tracing
from app.domains.ai.providers.client_cache import OrgProviderClients
from app.domains.ai.providers.errors import ProviderInternalError, ProviderTimeoutError
from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.openai.adapter import OpenAIEmbeddingProvider
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    EmbeddingRequest,
    EmbeddingResponse,
)
from app.domains.ai.providers.resilience import BreakerRegistry, ResilientChatProvider
from app.domains.chat.services.aux_llm import AuxRoute, usage_from_response

pytestmark = pytest.mark.asyncio

CATALOG = json.dumps(
    {
        "openai": {
            "gpt-x": {"input": 2, "output": 4, "cached_input": 1},
            "emb": {"input": 1, "output": 0},
        },
    }
)


@pytest.fixture(autouse=True)
def traces(monkeypatch: pytest.MonkeyPatch) -> list[LLMCallTrace]:
    recorded: list[LLMCallTrace] = []
    original = call_tracing.trace_llm_call

    def record(trace: LLMCallTrace) -> None:
        recorded.append(trace)
        original(trace)

    monkeypatch.setattr(call_tracing, "trace_llm_call", record)
    monkeypatch.setattr(settings, "model_price_catalog", CATALOG)
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")
    return recorded


class UsageChat:
    def __init__(self, *, fail: BaseException | None = None) -> None:
        self.fail = fail

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        if self.fail is not None:
            raise self.fail
        return ChatCompletionResponse(
            content='{"answer":"a","not_found":false,"citations":[]}',
            model=request.model or "gpt-x",
            prompt_tokens=1000,
            completion_tokens=100,
            total_tokens=1100,
            latency_ms=1,
            cached_prompt_tokens=400,
        )


class UsageStream(UsageChat):
    def __init__(self, chunks: list[ChatCompletionChunk], *, fail: BaseException | None = None):
        super().__init__()
        self.chunks = chunks
        self.stream_fail = fail

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        for chunk in self.chunks:
            yield chunk
        if self.stream_fail is not None:
            raise self.stream_fail


def _resilient(inner: Any) -> ResilientChatProvider:
    return ResilientChatProvider(inner, "openai", registry=BreakerRegistry())


def _req(model: str = "gpt-x") -> ChatCompletionRequest:
    return ChatCompletionRequest(prompt="the private prompt", model=model, json_mode=False)


# --- chat -----------------------------------------------------------------------------------


async def test_complete_traces_once_with_tokens_cost_and_tenant(
    traces: list[LLMCallTrace],
) -> None:
    with tenant_context_scope(ORG_A), llm_usage_ledger() as ledger:
        await _resilient(UsageChat()).complete(_req())
    [trace] = traces
    assert (trace.operation, trace.task_type, trace.credential_source) == (
        "chat",
        "chat",
        "platform",
    )
    assert trace.organization_id == str(ORG_A)
    assert (trace.input_tokens, trace.output_tokens, trace.cached_input_tokens) == (1000, 100, 400)
    # 600 uncached x 2 + 400 cached x 1 + 100 output x 4, per million.
    assert trace.cost_usd == Decimal("0.002")
    assert (ledger.calls, ledger.credential_source, ledger.cached_input_tokens) == (
        1,
        "platform",
        400,
    )
    assert "the private prompt" not in repr(trace)


async def test_complete_error_is_traced_with_a_safe_code(traces: list[LLMCallTrace]) -> None:
    with pytest.raises(ProviderTimeoutError):
        await _resilient(UsageChat(fail=ProviderTimeoutError("secret detail"))).complete(_req())
    [trace] = traces
    assert (trace.error_code, trace.cost_usd, trace.organization_id) == (
        "provider_timeout",
        None,
        None,
    )


async def test_stream_traces_reported_usage(traces: list[LLMCallTrace]) -> None:
    chunks = [
        ChatCompletionChunk(text_delta="a"),
        ChatCompletionChunk(
            text_delta="b",
            prompt_tokens=10,
            completion_tokens=2,
            cached_prompt_tokens=None,
            model="gpt-x-2026",
        ),
    ]
    with llm_task("chat_stream_unit"):
        got = [c async for c in _resilient(UsageStream(chunks)).stream(_req())]
    assert len(got) == 2
    [trace] = traces
    assert (trace.task_type, trace.model, trace.input_tokens, trace.output_tokens) == (
        "chat_stream_unit",
        "gpt-x-2026",
        10,
        2,
    )


async def test_stream_without_stream_method_traces_the_completion(
    traces: list[LLMCallTrace],
) -> None:
    got = [c async for c in _resilient(UsageChat()).stream(_req())]
    assert got[0].prompt_tokens == 1000
    assert [t.input_tokens for t in traces] == [1000]


async def test_stream_error_and_early_close_are_traced(traces: list[LLMCallTrace]) -> None:
    failing = UsageStream([ChatCompletionChunk(text_delta="a")], fail=ProviderTimeoutError("x"))
    with pytest.raises(ProviderTimeoutError):
        async for _ in _resilient(failing).stream(_req()):
            pass
    stream = _resilient(UsageStream([ChatCompletionChunk(text_delta="a")] * 3)).stream(_req())
    await stream.__anext__()
    await stream.aclose()
    assert [t.error_code for t in traces] == ["provider_timeout", "cancelled"]
    # A consumer closing after the single completion chunk is not an error.
    single = _resilient(UsageChat()).stream(_req())
    await single.__anext__()
    await single.aclose()
    assert [t.error_code for t in traces][-1] is None


@pytest.fixture
def org_factory(monkeypatch: pytest.MonkeyPatch) -> tuple[ProviderFactory, FakeResolver]:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)

    def build(
        factory: ProviderFactory, provider: str, api_key: str, base_url: str | None = None
    ) -> OrgProviderClients:
        client = SimpleNamespace(embeddings=SimpleNamespace(create=_embedding_create(api_key)))
        return OrgProviderClients(
            chat=FakeStreamingChat(api_key),
            embedding=OpenAIEmbeddingProvider(client=client, model_name="emb"),
        )

    monkeypatch.setattr("app.domains.ai.providers.factory.build_org_clients", build)
    factory = ProviderFactory()
    factory.resolver = FakeResolver()
    factory._chat_providers["openai"] = FakeChat("platform")
    platform_client = SimpleNamespace(embeddings=SimpleNamespace(create=_embedding_create("p")))
    factory._embedding_providers["openai"] = OpenAIEmbeddingProvider(
        client=platform_client, model_name="emb"
    )
    return factory, factory.resolver  # type: ignore[return-value]


def _embedding_create(tag: str, *, fail: bool = False) -> Any:
    async def create(*, model: str, input: list[str]) -> Any:
        if fail:
            raise RuntimeError("network down")
        return SimpleNamespace(
            data=[SimpleNamespace(index=i, embedding=[1.0]) for i, _ in enumerate(input)],
            model=model,
            usage=SimpleNamespace(prompt_tokens=7, total_tokens=7),
        )

    return create


@pytest.mark.isolation
async def test_org_calls_are_traced_against_their_own_org_and_key(
    org_factory: tuple[ProviderFactory, FakeResolver], traces: list[LLMCallTrace]
) -> None:
    factory, resolver = org_factory
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    chat = factory.get_chat_provider()
    embed = factory.get_embedding_provider()
    for org in (ORG_A, ORG_B):
        with tenant_context_scope(org):
            await chat.complete(_req())
            await embed.embed(EmbeddingRequest(texts=["t"], model="emb"))
    seen = [(t.operation, t.organization_id, t.credential_source) for t in traces]
    assert seen == [
        ("chat", str(ORG_A), "organization"),
        ("embedding", str(ORG_A), "organization"),
        ("chat", str(ORG_B), "platform"),
        ("embedding", str(ORG_B), "platform"),
    ]
    assert traces[1].input_tokens == 7
    assert traces[1].cost_usd == Decimal("0.000007")


async def test_bound_provider_traces_its_organization_without_tenant(
    org_factory: tuple[ProviderFactory, FakeResolver], traces: list[LLMCallTrace]
) -> None:
    from app.domains.ai.providers.context import ProviderContext

    factory, resolver = org_factory
    resolver.keys[ORG_B] = {"openai": (1, "key-b")}
    await factory.get_chat_provider_for(ProviderContext(ORG_B)).complete(_req())
    await factory.get_embedding_provider_for(ProviderContext(ORG_A)).embed(
        EmbeddingRequest(texts=["t"])
    )
    assert [(t.organization_id, t.credential_source) for t in traces] == [
        (str(ORG_B), "organization"),
        (str(ORG_A), "platform"),
    ]
    assert traces[1].model == "emb"


async def test_embedding_error_is_traced(traces: list[LLMCallTrace]) -> None:
    client = SimpleNamespace(embeddings=SimpleNamespace(create=_embedding_create("x", fail=True)))
    provider = OpenAIEmbeddingProvider(client=client, model_name="emb")
    with credential_source_scope("organization", ORG_A), pytest.raises(ProviderInternalError):
        await provider.embed(EmbeddingRequest(texts=["t"]))
    [trace] = traces
    assert (trace.error_code, trace.organization_id, trace.credential_source) == (
        "provider_internal",
        str(ORG_A),
        "organization",
    )


def test_call_organization_prefers_the_bound_one() -> None:
    assert call_tracing.call_organization(ORG_B) == str(ORG_B)
    with tenant_context_scope(ORG_A):
        assert call_tracing.call_organization() == str(ORG_A)
    assert call_tracing.call_organization() is None


# --- callers name their task ----------------------------------------------------------------


class ScopeRecorder(UsageChat):
    def __init__(self, content: str) -> None:
        super().__init__()
        self.content = content
        self.tasks: list[str | None] = []

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.tasks.append(current_llm_scope().task_type)
        response = await super().complete(request)
        return ChatCompletionResponse(
            content=self.content,
            model=response.model,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            latency_ms=1,
        )


async def test_rerank_and_judge_name_their_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.chat.services.rerank_service import (
        RerankCandidate,
        RerankService,
        RerankSettings,
    )
    from app.workers.evaluation import facade
    from app.workers.evaluation.judge import _evaluate_with_llm_judge_async

    rerank = ScopeRecorder(json.dumps({"scores": [{"key": "a", "score": 0.5}]}))
    factory = SimpleNamespace(get_chat_provider=lambda key=None: rerank)
    service = RerankService(provider_factory=factory)  # type: ignore[arg-type]
    await service.rerank(
        query="q",
        candidates=[RerankCandidate(key="a", text="t", similarity_score=0.5, original_rank=1)],
        enabled=True,
        final_top_k=1,
        settings_override=RerankSettings(
            enabled=True,
            provider_key="openai",
            model_name="gpt-x",
            batch_size=5,
            max_input_candidates=5,
        ),
    )
    assert rerank.tasks == ["rerank"]

    judge = ScopeRecorder(json.dumps({"faithfulness_score": 1, "answer_relevance_score": 1}))
    monkeypatch.setattr(
        facade(),
        "default_provider_factory",
        SimpleNamespace(get_chat_provider=lambda key=None: judge),
    )
    await _evaluate_with_llm_judge_async(
        model_name="gpt-x",
        question="q",
        expected_answer=None,
        generated_answer="a",
        retrieved_chunks=[],
    )
    assert judge.tasks == ["evaluation_judge"]


async def test_document_embedding_names_its_task() -> None:
    from app.domains.documents.services.embedding_service import EmbeddingService

    tasks: list[str | None] = []

    class Provider:
        async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
            tasks.append(current_llm_scope().task_type)
            return EmbeddingResponse(
                vectors=[[1.0]] * len(request.texts),
                model="emb",
                prompt_tokens=1,
                total_tokens=1,
                latency_ms=1,
            )

    service = EmbeddingService(provider=Provider(), model_name="emb", provider_type="openai")
    assert service.cost_per_million_tokens_usd == Decimal("1")
    chunk = SimpleNamespace(id=UUID(int=1), text="hello", token_count=1)
    await service.embed_chunks(chunks=[chunk])  # type: ignore[list-item]
    assert tasks == ["document_embedding"]


# --- cost of the answer and auxiliary calls -------------------------------------------------


def _profile(task: TaskType, cost_metadata: dict[str, Any]) -> ResolvedTaskProfile:
    return ResolvedTaskProfile(
        task_type=task,
        provider_type="openai",
        base_model="gpt-x",
        json_mode=True,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
        cost_metadata=cost_metadata,
    )


async def test_answer_is_costed_at_profile_rates_and_traced_as_its_task(
    traces: list[LLMCallTrace],
) -> None:
    from app.domains.chat.services.llm_service import LLMService

    rates = {
        "input_cost_per_million_tokens_usd": 10,
        "output_cost_per_million_tokens_usd": 10,
    }
    service = LLMService(provider=UsageChat(), model_name="gpt-x")
    result = await service.generate_answer(
        prompt="p", resolved_profile=_profile(TaskType.agentic, rates)
    )
    assert result.approximate_cost_usd == Decimal("0.011")
    assert traces[-1].task_type == "agentic"
    assert traces[-1].cost_usd == Decimal("0.011")
    plain = await service.generate_answer(prompt="p")
    assert plain.approximate_cost_usd == Decimal("0.002")
    assert traces[-1].task_type == "chat"
    explicit = LLMService(
        provider=UsageChat(),
        input_cost_per_million_tokens_usd=1.0,
        output_cost_per_million_tokens_usd=1.0,
    )
    assert (await explicit.generate_answer(prompt="p")).approximate_cost_usd == Decimal("0.0011")


def test_aux_usage_is_costed_from_the_catalogue() -> None:
    response = ChatCompletionResponse(
        content="{}",
        model="gpt-x",
        prompt_tokens=1000,
        completion_tokens=0,
        total_tokens=1000,
        latency_ms=1,
        cached_prompt_tokens=1000,
    )
    usage = usage_from_response(AuxRoute(provider_key="openai", model_name="gpt-x"), response)
    assert usage.cost_usd == Decimal("0.001")
