"""Grounded document tools on the chat pipeline's generation path (R13-04): the answer
prompt layout, the repair profile, and a flag when no model citation was valid."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.services import document_intelligence_tools as tools
from app.domains.ai.profile.schemas import ProfileSource, ResolvedTaskProfile, TaskType
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.llm_service import LLMAnswerResult
from tests.ai_content_support import stub_ai_restriction


@pytest.fixture(autouse=True)
def _no_restrictions(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_ai_restriction(monkeypatch)


ORG = uuid4()
DOC = uuid4()
CHUNK = uuid4()


def _profile(task_type: TaskType) -> ResolvedTaskProfile:
    return ResolvedTaskProfile(
        task_type=task_type,
        provider_type="openai",
        base_model=f"{task_type.value}-model",
        json_mode=True,
        streaming=False,
        source=ProfileSource.env_default,
        version=1,
    )


class _Retrieval:
    async def embed_and_retrieve(self, **_: Any) -> Any:
        return SimpleNamespace(
            embedding_prompt_tokens=10,
            embedding_model="emb",
            candidates=[
                SimpleNamespace(
                    document_id=DOC,
                    chunk_id=CHUNK,
                    filename="f.pdf",
                    page_number=1,
                    text="Remote work is allowed two days a week.",
                    similarity_score=1.0,
                )
            ],
        )


class _Llm:
    def __init__(self, chunk_id: str) -> None:
        self.chunk_id = chunk_id
        self.calls: list[dict[str, Any]] = []

    async def generate_answer(self, **kwargs: Any) -> LLMAnswerResult:
        self.calls.append(kwargs)
        return LLMAnswerResult(
            answer="Two days a week.",
            not_found=False,
            citations=[ParsedCitation(chunk_id=self.chunk_id)],
            model_name="m",
            prompt_tokens=3,
            completion_tokens=2,
            total_tokens=5,
            approximate_cost_usd=Decimal("0"),
            latency_ms=1,
            retry_count=0,
            used_fallback_parser=False,
        )


def _service(llm: _Llm) -> tools.DocumentIntelligenceToolService:
    @asynccontextmanager
    async def _scope() -> Any:
        yield object()

    return tools.DocumentIntelligenceToolService(
        session_factory=_scope,  # type: ignore[arg-type]
        query_retrieval_service=_Retrieval(),  # type: ignore[arg-type]
        llm_service=llm,  # type: ignore[arg-type]
    )


def _admin() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=str(ORG),
        email=None,
        roles=["admin"],
        auth_provider="app",
    )


@pytest.fixture
def agentic_profile(monkeypatch: pytest.MonkeyPatch) -> ResolvedTaskProfile:
    profile = _profile(TaskType.agentic)

    async def _resolve(*_: Any, **__: Any) -> ResolvedTaskProfile:
        return profile

    monkeypatch.setattr(tools, "resolve_task_profile_cached", _resolve)
    return profile


async def test_valid_citation_uses_the_layout_and_the_repair_profile(
    monkeypatch: pytest.MonkeyPatch, agentic_profile: ResolvedTaskProfile
) -> None:
    utility = _profile(TaskType.utility)

    async def _utility(*_: Any, **__: Any) -> ResolvedTaskProfile:
        return utility

    monkeypatch.setattr(tools, "resolve_utility_profile_cached", _utility)
    monkeypatch.setattr(settings, "prompt_cache_layout_enabled", True)
    llm = _Llm(str(CHUNK))
    result = await _service(llm)._run_grounded_answer(
        question="q", principal=_admin(), document_ids=[], top_k=2, rerank=False
    )
    assert result["not_found"] is False
    assert result["citations"][0]["chunk_id"] == str(CHUNK)
    # Rerank off: no rerank score in citations, as in the confidence signals.
    assert result["citations"][0]["rerank_score"] is None
    assert result["debug"]["citation_fallback_used"] is False
    call = llm.calls[0]
    assert call["resolved_profile"] is agentic_profile
    assert call["repair_profile"] is utility
    # R12-04 cache layout: static system message plus the organization's cache key.
    assert call["system_message"]
    assert call["prompt_cache_key"]


async def test_fake_citation_is_flagged_and_a_failed_utility_lookup_uses_the_answer_profile(
    monkeypatch: pytest.MonkeyPatch, agentic_profile: ResolvedTaskProfile
) -> None:
    async def _fail(*_: Any, **__: Any) -> ResolvedTaskProfile:
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(tools, "resolve_utility_profile_cached", _fail)
    llm = _Llm(str(uuid4()))
    result = await _service(llm)._run_grounded_answer(
        question="q", principal=_admin(), document_ids=[], top_k=2, rerank=False
    )
    assert result["debug"]["citation_fallback_used"] is True
    assert llm.calls[0]["repair_profile"] is agentic_profile
