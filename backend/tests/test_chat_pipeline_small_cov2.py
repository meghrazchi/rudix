"""Coverage round 2: chat pipeline request helpers, session scope, runner and controls."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.application.chat.pipeline import controls, request_helpers, sessions
from app.application.chat.pipeline.runner import ChatStageTimeoutError, StageRunner
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalResult
from app.domains.chat.services.rerank_service import RerankDiagnostics, RerankedCandidate
from app.domains.chat.services.rerank_service import RerankResult as RerankOut
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.prompt_templates.services.rendering import PromptTemplateValidationError

pytestmark = pytest.mark.asyncio


def _principal(user_id: str, organization_id: str | None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal.model_construct(
        user_id=user_id,
        organization_id=organization_id,
        email="u@example.com",
        roles=["member"],
        auth_provider="app",
    )


# ---------------------------------------------------------------- request helpers


async def test_principal_context_errors_are_403() -> None:
    with pytest.raises(HTTPException) as no_org:
        request_helpers._principal_user_and_org(_principal(str(uuid4()), None))
    assert no_org.value.status_code == 403
    assert no_org.value.detail == "No active organization context for principal"
    with pytest.raises(HTTPException) as bad:
        request_helpers._principal_user_and_org(_principal("not-a-uuid", str(uuid4())))
    assert bad.value.status_code == 403
    assert bad.value.detail == "Principal identity context is invalid"
    user, org = uuid4(), uuid4()
    assert request_helpers._principal_user_and_org(_principal(str(user), str(org))) == (user, org)


async def test_request_id_prefers_state_then_header() -> None:
    def request(state_id: Any, header: str | None) -> Any:
        headers = {"x-request-id": header} if header else {}
        return SimpleNamespace(
            state=SimpleNamespace(request_id=state_id), headers=SimpleNamespace(get=headers.get)
        )

    assert request_helpers._request_id_from_request(request("req-1", "hdr")) == "req-1"
    assert request_helpers._request_id_from_request(request("  ", "hdr")) == "hdr"
    assert request_helpers._request_id_from_request(request(None, None)) is None


async def test_qdrant_client_prefers_injected_sync_client(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    monkeypatch.setattr(request_helpers.qdrant_module, "injected_sync_client", lambda: sentinel)
    assert request_helpers._get_qdrant_client() is sentinel
    async_client = object()
    monkeypatch.setattr(request_helpers.qdrant_module, "injected_sync_client", lambda: None)
    monkeypatch.setattr(
        request_helpers.qdrant_module, "get_async_search_client", lambda: async_client
    )
    assert request_helpers._get_qdrant_client() is async_client


# ---------------------------------------------------------------- session scope


async def test_read_phase_closes_opened_resources_when_binding_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _Factory:
        async def __aenter__(self) -> Any:
            events.append("open")
            return SimpleNamespace(info={})

        async def __aexit__(self, *_exc: object) -> None:
            events.append("close")

    async def failing_bind(_session: Any, _org: Any) -> None:
        raise RuntimeError("cannot bind tenant")

    monkeypatch.setattr(sessions, "bind_pipeline_session", failing_bind)
    scope = sessions.ShortSessionScope(organization_id=uuid4(), session_factory=_Factory)
    with pytest.raises(RuntimeError, match="cannot bind tenant"):
        async with scope.read():
            raise AssertionError("the read phase must not start")
    assert events == ["open", "close"]


async def test_scope_requires_exactly_one_session_source() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        sessions.ShortSessionScope(organization_id=uuid4())


# ---------------------------------------------------------------- runner


async def test_stage_timeout_error_from_inside_a_stage_is_not_rewrapped() -> None:
    hook_calls: list[tuple[str, str]] = []

    class _Stage:
        name = "retrieve"
        runs_when_terminal = False
        optional = True

        async def run(self, ctx: Any) -> None:
            raise ChatStageTimeoutError("inner-stage")

    ctx = SimpleNamespace(deadline=None, terminal=False, background_tasks=[])
    runner = StageRunner(
        [_Stage()],  # type: ignore[list-item]
        timeouts={"retrieve": 5.0},
        degradation_hook=lambda _ctx, stage, reason: hook_calls.append((stage, reason)),
    )
    with pytest.raises(ChatStageTimeoutError) as caught:
        await runner.run(ctx)  # type: ignore[arg-type]
    assert caught.value.stage == "inner-stage"
    assert hook_calls == []


# ---------------------------------------------------------------- controls


def _chunk(**kw: Any) -> RetrievedChunk:
    base: dict[str, Any] = {
        "document_id": uuid4(),
        "chunk_id": uuid4(),
        "filename": "a.pdf",
        "page_number": 1,
        "text": "text",
        "similarity_score": 0.9,
        "original_rank": 1,
    }
    base.update(kw)
    return RetrievedChunk(**base)


def _diagnostics() -> RerankDiagnostics:
    return RerankDiagnostics(
        enabled=True,
        provider_key=None,
        model_name=None,
        requested_count=1,
        reranked_count=1,
        selected_count=1,
        batch_count=1,
        latency_ms=1,
        fallback_used=False,
        fallback_reason=None,
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        approximate_cost_usd=Decimal("0"),
        timeout_seconds=None,
        batch_size=1,
        max_input_candidates=1,
        max_candidate_chars=1,
    )


async def test_rerank_drops_candidates_unknown_to_the_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    known = _chunk()
    result = RerankOut(
        candidates=[
            RerankedCandidate("ghost-chunk", 0.5, 2, 0.4, 2, 1),
            RerankedCandidate(str(known.chunk_id), 0.9, 1, 0.8, 1, 2),
        ],
        diagnostics=_diagnostics(),
    )
    monkeypatch.setattr(controls._rerank_service, "rerank", AsyncMock(return_value=result))
    selected, out = await controls._rerank_chunks(
        query="q", chunks=[known], enabled=True, final_top_k=3
    )
    assert [c.chunk_id for c in selected] == [known.chunk_id]
    assert selected[0].final_rank == 2 and selected[0].rerank_score == 0.8
    assert out is result


async def test_missing_answer_template_is_a_safe_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        controls._prompt_template_service,
        "resolve_active_version",
        AsyncMock(side_effect=PromptTemplateValidationError("secret template internals")),
    )
    with pytest.raises(HTTPException) as caught:
        await controls._resolve_answer_prompt_version(AsyncMock(), organization_id=uuid4())
    assert caught.value.status_code == 503
    assert caught.value.detail == {
        "code": "prompt_template_unavailable",
        "message": "Answer prompt template is unavailable",
    }
    assert "secret" not in str(caught.value.detail)


@pytest.mark.parametrize("configured", [True, False])
async def test_rewrite_preview_flag_falls_back_to_the_setting(
    configured: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        controls._feature_flag_service,
        "is_enabled",
        AsyncMock(side_effect=RuntimeError("flag store down")),
    )
    monkeypatch.setattr(settings, "feature_enable_query_rewrite_preview", configured)
    monkeypatch.setattr(controls, "log_query_event", lambda **kw: events.append(kw))
    org = uuid4()
    assert (
        await controls._resolve_query_rewrite_preview_enabled(AsyncMock(), organization_id=org)
        is configured
    )
    assert events[0]["event"] == "query.rewrite_preview.feature_flag_fallback"
    assert events[0]["error"] == "RuntimeError" and events[0]["organization_id"] == str(org)


async def test_graph_expansion_runs_when_no_precomputed_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = GraphRetrievalResult(graph_context_enabled=True)
    expand = AsyncMock(return_value=empty)
    monkeypatch.setattr(controls._graph_retrieval_service, "expand", expand)
    org, vector = uuid4(), [_chunk()]
    chunks, result = await controls._augment_retrieval_with_graph_context(
        AsyncMock(),
        organization_id=org,
        question="who owns X?",
        vector_chunks=vector,
        allowed_document_ids=[uuid4()],
        graph_enabled=True,
    )
    assert chunks is vector and result is empty
    assert expand.await_args.kwargs["organization_id"] == org
    assert expand.await_args.kwargs["graph_enabled"] is True
