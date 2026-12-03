"""Graph extraction on the organization's provider, with its cost per document (R14-04).

Covers the route (organization-bound provider, ``GRAPH_EXTRACTION_MODEL_PROFILE``), the
token and cost totals of the extraction services, the ``document.graph_extraction`` usage
event the worker writes, the document id on every traced call, and safe logs.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.core import langfuse_tracer
from app.core.config import settings
from app.core.llm_call_context import credential_source_scope, current_llm_scope, llm_task
from app.core.llm_call_tracing import build_llm_call_trace, trace_llm_call
from app.domains.ai.profile import service as profile_service
from app.domains.ai.profile.schemas import ProfileSource, ResolvedTaskProfile, TaskType
from app.domains.ai.providers import factory as factory_module
from app.domains.chat.services.aux_llm import AuxRoute
from app.domains.graph.services import entity_extraction_service as entity_module
from app.domains.graph.services import extraction_routing as routing
from app.domains.graph.services import relation_extraction_service as relation_module
from app.domains.graph.services.entity_extraction_service import EntityExtractionService
from app.domains.graph.services.extraction_routing import (
    ExtractionRoute,
    ExtractionUsage,
    default_extraction_route,
    resolve_extraction_route,
)
from app.domains.graph.services.relation_extraction_service import RelationExtractionService
from app.workers import document_tasks
from app.workers.ingestion import graph_usage
from app.workers.ingestion.errors import DocumentPipelineTransientError

ORG = uuid4()
PRICES = json.dumps({"openai": {"m": {"input": 1, "output": 2}}})


def _response(content: str, prompt: int = 1_000_000, completion: int = 500_000) -> Any:
    return SimpleNamespace(
        content=content, prompt_tokens=prompt, completion_tokens=completion, model="m"
    )


class _Provider:
    def __init__(self, content: str) -> None:
        self.content = content
        self.requests: list[Any] = []
        self.documents: list[str | None] = []

    async def complete(self, request: Any) -> Any:
        self.requests.append(request)
        self.documents.append(current_llm_scope().document_id)
        return _response(self.content)


def _route(provider: Any, model: str = "m") -> ExtractionRoute:
    return ExtractionRoute(
        provider=provider, aux=AuxRoute(provider_key="openai", model_name="m"), model=model
    )


def _profile() -> ResolvedTaskProfile:
    return ResolvedTaskProfile(
        task_type=TaskType.utility,
        provider_type="anthropic",
        base_model="helper-model",
        json_mode=True,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
    )


@pytest.fixture(autouse=True)
def _prices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "model_price_catalog", PRICES)


# ---------------------------------------------------------------------------
# Usage totals
# ---------------------------------------------------------------------------


def test_usage_adds_tokens_and_catalogue_cost_and_merges() -> None:
    usage = ExtractionUsage()
    aux = AuxRoute(provider_key="openai", model_name="m")
    usage.add(aux, _response("{}"))
    other = ExtractionUsage()
    other.add(aux, _response("{}", prompt=0, completion=0))
    usage.merge(other)
    usage.merge(ExtractionUsage())
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (2, 1_000_000, 500_000)
    assert usage.cost_usd == Decimal("2")
    assert (usage.provider_key, usage.model_name) == ("openai", "m")


def test_unreadable_usage_counts_the_call_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: Any) -> Any:
        raise ValueError("secret prompt text")

    warnings: list[dict[str, Any]] = []
    monkeypatch.setattr(routing, "usage_from_response", broken)
    monkeypatch.setattr(
        routing, "logger", SimpleNamespace(warning=lambda e, **kw: warnings.append(kw))
    )
    usage = ExtractionUsage()
    usage.add(AuxRoute(provider_key=None, model_name="m"), object())
    assert usage.calls == 1 and usage.input_tokens == 0
    assert warnings == [{"error_type": "ValueError"}]


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


class _Factory:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, str | None]] = []

    def get_chat_provider_for(self, ctx: Any, provider_key: str | None = None) -> Any:
        self.calls.append((ctx, provider_key))
        return "bound-provider"


def _no_session() -> Any:
    raise AssertionError("the default route reads no profile")


def test_default_route_binds_the_organization_and_keeps_the_default_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _Factory()
    monkeypatch.setattr(factory_module, "default_provider_factory", fake)
    route = asyncio.run(resolve_extraction_route(ORG, session_factory=_no_session))
    ctx, key = fake.calls[0]
    assert (ctx.organization_id, ctx.task_type, key) == (ORG, "graph_extraction", None)
    assert route.provider == "bound-provider"
    assert (route.model, route.task_type) == ("", "graph_extraction")
    assert default_extraction_route("p").aux.provider_key is None


@asynccontextmanager
async def _session() -> Any:
    yield SimpleNamespace()


def test_utility_option_uses_the_organization_utility_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _Factory()
    seen: list[UUID] = []

    async def chat_profile(db: Any, *, organization_id: UUID, task_type: TaskType) -> Any:
        seen.append(organization_id)
        assert task_type is TaskType.chat
        return "chat"

    async def utility_profile(db: Any, *, organization_id: UUID, chat_profile: Any) -> Any:
        assert chat_profile == "chat"
        return _profile()

    monkeypatch.setattr(settings, "graph_extraction_model_profile", "utility")
    monkeypatch.setattr(factory_module, "default_provider_factory", fake)
    monkeypatch.setattr(profile_service, "resolve_task_profile_cached", chat_profile)
    monkeypatch.setattr(profile_service, "resolve_utility_profile_cached", utility_profile)

    route = asyncio.run(resolve_extraction_route(ORG, session_factory=_session))

    ctx, key = fake.calls[0]
    assert seen == [ORG]
    assert (ctx.organization_id, ctx.task_type, key) == (ORG, "utility", "anthropic")
    assert (route.model, route.task_type) == ("helper-model", "utility")
    assert route.aux.model_name == "helper-model"


def test_unreadable_profile_keeps_the_default_route(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Factory()
    warnings: list[dict[str, Any]] = []

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("postgres://user:secret@db")

    monkeypatch.setattr(settings, "graph_extraction_model_profile", "utility")
    monkeypatch.setattr(factory_module, "default_provider_factory", fake)
    monkeypatch.setattr(profile_service, "resolve_task_profile_cached", broken)
    monkeypatch.setattr(
        routing, "logger", SimpleNamespace(warning=lambda e, **kw: warnings.append(kw))
    )
    route = asyncio.run(resolve_extraction_route(ORG, session_factory=_session))
    assert (route.model, route.task_type) == ("", "graph_extraction")
    assert fake.calls[0][1] is None
    assert warnings == [{"organization_id": str(ORG), "error_type": "RuntimeError"}]


# ---------------------------------------------------------------------------
# Extraction services
# ---------------------------------------------------------------------------

_ENTITIES = json.dumps(
    {
        "entities": [
            {
                "type": "vendor",
                "name": "Acme",
                "original_name": "Acme",
                "aliases": [],
                "language": "en",
                "confidence": 0.9,
                "evidence_span": "Acme",
                "source_chunk_index": 0,
            }
        ]
    }
)
_RELATIONS = json.dumps(
    {
        "relations": [
            {
                "from_entity_name": "Acme",
                "to_entity_name": "Beta",
                "rel_type": "OWNS",
                "confidence": 0.9,
                "evidence_span": "Acme owns Beta",
                "source_chunk_index": 0,
            }
        ]
    }
)


def test_entity_extraction_uses_the_route_model_and_totals_usage() -> None:
    provider = _Provider(_ENTITIES)
    service = EntityExtractionService(batch_size=1, max_concurrent_batches=1)
    result = asyncio.run(
        service.extract_from_chunks(
            chunks=[(0, "Acme"), (1, "Acme again")],
            organization_id=str(ORG),
            route=_route(provider, model="helper-model"),
        )
    )
    assert [r.model for r in provider.requests] == ["helper-model", "helper-model"]
    assert result.usage.calls == 2
    assert result.usage.input_tokens == 2_000_000
    assert result.usage.cost_usd == Decimal("4")


def test_relation_extraction_uses_the_route_model_and_totals_usage() -> None:
    provider = _Provider(_RELATIONS)
    service = RelationExtractionService(batch_size=5, max_concurrent_batches=1)
    names = {"acme": uuid4(), "beta": uuid4()}
    result = asyncio.run(
        service.extract_from_chunks(
            chunks=[(0, "Acme owns Beta")],
            entity_name_to_id=names,
            entity_names_by_chunk={0: ["Acme", "Beta"]},
            organization_id=str(ORG),
            route=_route(provider),
        )
    )
    assert provider.requests[0].model == "m"
    assert len(result.relations) == 1
    assert (result.usage.calls, result.usage.output_tokens) == (1, 500_000)


class _TraceProvider(_Provider):
    """Builds the call trace the provider layer would, from the scope of the call."""

    def __init__(self, content: str) -> None:
        super().__init__(content)
        self.task_types: list[str | None] = []
        self.traces: list[Any] = []

    async def complete(self, request: Any) -> Any:
        self.task_types.append(current_llm_scope().task_type)
        self.traces.append(
            build_llm_call_trace(
                operation="chat", provider="openai", model="m", organization_id=ORG
            )
        )
        return await super().complete(request)


def _run_both_services(route_for: Any, document_id: Any) -> list[_TraceProvider]:
    entity_provider = _TraceProvider(_ENTITIES)
    relation_provider = _TraceProvider(_RELATIONS)

    async def _run() -> None:
        with llm_task("utility", document_id=document_id):
            await EntityExtractionService(batch_size=5).extract_from_chunks(
                chunks=[(0, "Acme")],
                organization_id=str(ORG),
                route=route_for(entity_provider),
            )
            await RelationExtractionService(batch_size=5).extract_from_chunks(
                chunks=[(0, "Acme owns Beta")],
                entity_name_to_id={"acme": uuid4(), "beta": uuid4()},
                entity_names_by_chunk={0: ["Acme", "Beta"]},
                organization_id=str(ORG),
                route=route_for(relation_provider),
            )

    asyncio.run(_run())
    return [entity_provider, relation_provider]


def test_real_services_trace_with_the_utility_route_task_type() -> None:
    document_id = uuid4()

    def utility_route(provider: Any) -> ExtractionRoute:
        return ExtractionRoute(
            provider=provider,
            aux=AuxRoute(provider_key="openai", model_name="m"),
            model="helper-model",
            task_type="utility",
        )

    for provider in _run_both_services(utility_route, document_id):
        assert provider.task_types == ["utility"]
        assert provider.documents == [str(document_id)]
        assert [t.task_type for t in provider.traces] == ["utility"]
        assert [t.document_id for t in provider.traces] == [str(document_id)]


def test_real_services_trace_as_graph_extraction_on_the_default_route() -> None:
    document_id = uuid4()
    for provider in _run_both_services(default_extraction_route, document_id):
        assert provider.task_types == ["graph_extraction"]
        assert [t.task_type for t in provider.traces] == ["graph_extraction"]
        assert provider.documents == [str(document_id)]


@pytest.mark.parametrize("module", [entity_module, relation_module])
def test_invalid_output_and_provider_errors_log_no_text(
    module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        module,
        "logger",
        SimpleNamespace(
            warning=lambda e, **kw: logged.append((e, kw)),
            debug=lambda e, **kw: logged.append((e, kw)),
        ),
    )
    bad = json.dumps({"entities": [{"name": "Private Name"}], "relations": [{"x": "Private"}]})

    class _Failing:
        calls = 0

        async def complete(self, request: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("Private Name leaked in provider error")
            return _response(bad)

    if module is entity_module:
        coro = EntityExtractionService(max_retries=1).extract_from_chunks(
            chunks=[(0, "Private Name")], route=_route(_Failing())
        )
    else:
        coro = RelationExtractionService(max_retries=1).extract_from_chunks(
            chunks=[(0, "Private Name")],
            entity_name_to_id={},
            entity_names_by_chunk={},
            route=_route(_Failing()),
        )
    result = asyncio.run(coro)
    assert result.validation_errors == 1 and result.usage.calls == 1
    assert "Private" not in repr(logged)
    assert any(kw.get("error") == "schema_validation_error" for _, kw in logged)


def test_unknown_relation_entities_are_logged_without_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(
        relation_module, "logger", SimpleNamespace(debug=lambda e, **kw: logged.append(kw))
    )
    result = asyncio.run(
        RelationExtractionService().extract_from_chunks(
            chunks=[(0, "Acme owns Beta")],
            entity_name_to_id={},
            entity_names_by_chunk={},
            route=_route(_Provider(_RELATIONS)),
        )
    )
    assert result.skipped_unknown_entity == 1
    assert logged == [{"rel_type": "OWNS"}]


# ---------------------------------------------------------------------------
# Trace carries the document id
# ---------------------------------------------------------------------------


def test_trace_carries_the_document_id_and_tasks_inherit_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = uuid4()
    with llm_task("graph_extraction", document_id=document_id):
        with llm_task("graph_extraction"):
            trace = build_llm_call_trace(
                operation="chat", provider="openai", model="m", organization_id=ORG
            )
    assert trace.document_id == str(document_id)
    assert current_llm_scope().document_id is None
    plain = build_llm_call_trace(
        operation="chat", provider="openai", model="m", organization_id=ORG
    )
    assert plain.document_id is None

    client = MagicMock()
    monkeypatch.setattr(langfuse_tracer, "_langfuse_client", client)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    trace_llm_call(trace)
    assert client.trace.call_args.kwargs["metadata"]["document_id"] == str(document_id)


# ---------------------------------------------------------------------------
# Worker: one usage event per document
# ---------------------------------------------------------------------------


class _UsageRepo:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.events: list[dict[str, Any]] = []

    async def create_usage_event(self, session: Any, **kwargs: Any) -> None:
        if self.error is not None:
            raise self.error
        from app.core.llm_call_context import current_usage_ledger

        ledger = current_usage_ledger()
        kwargs["ledger_source"] = ledger.credential_source if ledger else None
        self.events.append(kwargs)


class _Graph:
    async def start_extraction_run(self, **_: Any) -> None:
        return None

    async def finish_extraction_run(self, **_: Any) -> None:
        return None

    async def clear_document_graph_facts(self, **_: Any) -> None:
        return None


def _document() -> Any:
    return SimpleNamespace(
        id=uuid4(),
        organization_id=ORG,
        uploaded_by_user_id=uuid4(),
        language="en",
        graph_extraction_run_id=None,
    )


def _install_worker(
    monkeypatch: pytest.MonkeyPatch, extract: Any, repo: _UsageRepo, *, strict: bool = False
) -> list[Any]:
    sessions: list[Any] = []

    class _Session:
        async def commit(self) -> None:
            sessions.append("commit")

    @asynccontextmanager
    async def session_local() -> Any:
        yield _Session()

    async def status(*_: Any, **__: Any) -> None:
        return None

    async def no_writes(*_: Any, **__: Any) -> Any:
        return []

    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "feature_enable_entity_extraction", True)
    monkeypatch.setattr(settings, "feature_enable_relation_extraction", False)
    monkeypatch.setattr(settings, "entity_extraction_strict_mode", strict)
    monkeypatch.setattr(document_tasks, "SessionLocal", session_local)
    monkeypatch.setattr(document_tasks, "_usage_repository", repo)
    monkeypatch.setattr(document_tasks, "_graph_service", _Graph())
    monkeypatch.setattr(document_tasks, "_update_document_graph_status_async", status)
    monkeypatch.setattr(
        document_tasks, "_entity_extraction_service", SimpleNamespace(extract_from_chunks=extract)
    )
    from app.workers.ingestion import graph as graph_module

    monkeypatch.setattr(graph_module, "document_provenance", no_writes)
    monkeypatch.setattr(graph_module, "collect_entity_writes", no_writes)
    monkeypatch.setattr(graph_module, "write_entity_rows", no_writes)
    return sessions


async def _run_extraction(document: Any) -> dict[str, int]:
    return await document_tasks._run_document_graph_extraction_async(
        document,
        request_id=None,
        organization_id=None,
        user_id=None,
        pipeline_type="document.process",
        chunk_pairs=[(0, "Acme")],
        chunk_id_by_index={0: uuid4()},
        page_by_index={0: 1},
    )


def _extract_with_usage(seen: list[Any]) -> Any:
    async def extract(**kwargs: Any) -> Any:
        scope = current_llm_scope()
        seen.append((kwargs["route"], scope.document_id, scope.task_type))
        usage = ExtractionUsage()
        with credential_source_scope("organization", ORG):
            from app.core.llm_call_context import current_usage_ledger

            ledger = current_usage_ledger()
            assert ledger is not None
            ledger.record("organization")
        usage.add(AuxRoute(provider_key="openai", model_name="m"), _response("{}"))
        return SimpleNamespace(
            entities=[],
            usage=usage,
            batch_count=1,
            validation_errors=0,
            llm_errors=0,
            total_chunks=1,
        )

    return extract


@pytest.mark.asyncio
async def test_worker_records_one_usage_event_per_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []
    repo = _UsageRepo()
    sessions = _install_worker(monkeypatch, _extract_with_usage(seen), repo)
    document = _document()

    await _run_extraction(document)

    route, scoped_document, scoped_task = seen[0]
    assert route.provider is not None and route.task_type == "graph_extraction"
    assert scoped_document == str(document.id)
    assert scoped_task == "graph_extraction"
    assert len(repo.events) == 1 and sessions == ["commit"]
    event = repo.events[0]
    assert event["event_type"] == graph_usage.GRAPH_EXTRACTION_EVENT
    assert event["organization_id"] == ORG
    assert event["user_id"] == document.uploaded_by_user_id
    assert (event["input_tokens"], event["output_tokens"]) == (1_000_000, 500_000)
    assert event["cost_usd"] == Decimal("2")
    assert event["task_type"] == "graph_extraction"
    assert event["ledger_source"] == "organization"
    assert event["metadata"] == {"document_id": str(document.id), "llm_calls": 1}


@pytest.mark.asyncio
async def test_worker_traces_with_the_route_task_type_in_utility_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers.ingestion import graph as graph_module

    seen: list[Any] = []
    repo = _UsageRepo()
    _install_worker(monkeypatch, _extract_with_usage(seen), repo)
    utility = ExtractionRoute(
        provider=object(),
        aux=AuxRoute(provider_key="anthropic", model_name="helper-model"),
        model="helper-model",
        task_type="utility",
    )

    async def resolve(*_: Any, **__: Any) -> ExtractionRoute:
        return utility

    monkeypatch.setattr(graph_module, "resolve_extraction_route", resolve)
    await _run_extraction(_document())

    # The trace scope and the usage event name the same task type.
    assert seen[0][2] == "utility"
    assert repo.events[0]["task_type"] == "utility"


@pytest.mark.asyncio
async def test_worker_records_usage_even_when_strict_mode_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []
    repo = _UsageRepo()
    inner = _extract_with_usage(seen)

    _install_worker(monkeypatch, inner, repo, strict=True)
    from app.workers.ingestion import graph as graph_module

    async def failing(*_: Any, **__: Any) -> Any:
        raise RuntimeError("write failed")

    monkeypatch.setattr(graph_module, "collect_entity_writes", failing)
    with pytest.raises(DocumentPipelineTransientError):
        await _run_extraction(_document())
    assert len(repo.events) == 1


@pytest.mark.asyncio
async def test_worker_records_nothing_without_calls_and_survives_usage_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_calls(**_: Any) -> Any:
        return SimpleNamespace(
            entities=[], batch_count=0, validation_errors=0, llm_errors=0, total_chunks=0
        )

    repo = _UsageRepo()
    _install_worker(monkeypatch, no_calls, repo)
    assert await _run_extraction(_document()) == {"entity_count": 0, "relation_count": 0}
    assert repo.events == []

    warnings: list[dict[str, Any]] = []
    failing = _UsageRepo(RuntimeError("postgres://user:secret@db"))
    _install_worker(monkeypatch, _extract_with_usage([]), failing)
    monkeypatch.setattr(
        graph_usage, "logger", SimpleNamespace(warning=lambda e, **kw: warnings.append(kw))
    )
    await _run_extraction(_document())
    assert warnings and warnings[0]["error_type"] == "RuntimeError"
    assert "secret" not in repr(warnings)
