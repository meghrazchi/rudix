"""Grounding and final answer of ``tool_loop`` runs (R13-04): the answer goes through the
chat pipeline's grounded generation and verification, fed only with chunks the run
retrieved; fake chunk IDs are rejected, unsupported claims removed, not-found preserved,
other organizations' chunks never reach the prompt, and failures stay safe."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_support import (
    CHUNK,
    CHUNK_TEXT,
    DOC_A,
    ScriptedProvider,
    final,
    loop_request,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    seed_cited_chunk,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import (
    AgentRuntimeMode,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentRuntime, ToolRegistry
from app.domains.agents.services import tool_loop_answer as answer_module
from app.domains.agents.services.tool_loop_answer import (
    NOT_FOUND_RESPONSE,
    ToolLoopFinalAnswer,
)
from app.domains.agents.services.tool_loop_evidence import RunEvidence
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult
from app.domains.chat.services.grounded_generation import GroundedAnswerGenerator
from app.domains.chat.services.llm_service import LLMAnswerResult, TransientLLMServiceError
from app.models.enums import AgentRunStatus

pytestmark = [pytest.mark.usefixtures("tool_loop_mode"), pytest.mark.isolation]

CHUNK_2 = "44444444-4444-4444-4444-444444444444"
DOC_2 = "55555555-5555-5555-5555-555555555555"
OTHER_CHUNK = "66666666-6666-6666-6666-666666666666"
OTHER_DOC = "77777777-7777-7777-7777-777777777777"
FAKE_CHUNK = "99999999-9999-9999-9999-999999999999"
OTHER_ORG_TEXT = "OTHER-ORGANIZATION-SECRET-PASSAGE"
PROVIDER_SECRET = "sk-provider-secret-detail"


def _llm_result(answer: str, *chunk_ids: str, not_found: bool = False) -> LLMAnswerResult:
    return LLMAnswerResult(
        answer=answer,
        not_found=not_found,
        citations=[ParsedCitation(chunk_id=chunk_id) for chunk_id in chunk_ids],
        model_name="gpt-final",
        prompt_tokens=200,
        completion_tokens=20,
        total_tokens=220,
        approximate_cost_usd=Decimal("0.004"),
        latency_ms=5,
        retry_count=0,
        used_fallback_parser=False,
        provider_key="openai",
        repair_usage=(
            AuxCallUsage(
                provider_key="openai",
                model_name="helper",
                prompt_tokens=8,
                completion_tokens=2,
                cost_usd=Decimal("0.0001"),
            ),
        ),
    )


class _Llm:
    def __init__(self, result: LLMAnswerResult | Exception) -> None:
        self.result = result
        self.prompts: list[str] = []

    async def generate_answer(self, **kwargs: Any) -> LLMAnswerResult:
        self.prompts.append(str(kwargs["prompt"]))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Verifier:
    def __init__(self, final_answer: str, unsupported: int) -> None:
        self.final_answer = final_answer
        self.unsupported = unsupported
        self.calls = 0

    async def verify(self, **_: Any) -> GroundedVerifierResult:
        self.calls += 1
        return GroundedVerifierResult(
            applied=True,
            verdict="partially_supported",
            verification_score=0.5,
            claim_count=2,
            supported_claim_count=1,
            partially_supported_claim_count=0,
            unsupported_claim_count=self.unsupported,
            unverifiable_claim_count=0,
            final_answer=self.final_answer,
            usage=AuxCallUsage(provider_key="openai", model_name="helper", prompt_tokens=30),
        )


class _PolicyRepository:
    def __init__(self, policy: Any = None) -> None:
        self.policy = policy

    async def get_active(self, _session: AsyncSession, *, organization_id: UUID) -> Any:
        del organization_id
        return self.policy


def _citation(chunk_id: str, document_id: str = DOC_A) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "chunk_id": chunk_id,
        "filename": "Policy.pdf",
        "similarity_score": 0.8,
        "rerank_score": 0.9,
    }


def _registry(
    *,
    answer_citations: list[str] | None = None,
    answer_not_found: bool = False,
    read_ids: list[str] | None = None,
) -> ToolRegistry:
    cited = [CHUNK] if answer_citations is None else answer_citations

    async def answer(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {
            "response": NOT_FOUND_RESPONSE if answer_not_found else "Two days a week.",
            "not_found": answer_not_found,
            "citations": [] if answer_not_found else [_citation(c) for c in cited],
            "confidence": {"score": 0.8, "category": "high"},
            "debug": {"provider_key": "openai", "usage": {"total_tokens": 40}},
        }

    async def compare(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {
            "comparison": "Doc 2 allows three days.",
            "not_found": False,
            "citations": [_citation(CHUNK_2, DOC_2)],
        }

    async def read_chunks(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {"items": [{"chunk_id": chunk_id} for chunk_id in (read_ids or [])]}

    async def search(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {"total": 0, "items": []}

    registry = ToolRegistry()
    for name, handler in (
        ("answer_from_context", answer),
        ("compare_documents", compare),
        ("read_chunks", read_chunks),
        ("search_documents", search),
    ):
        registry.register_tool(
            spec=ToolSpec(
                name=name,
                description=f"Test tool {name} for grounding.",
                capability="documents.read",
                effect_policy=ToolEffectPolicy.read_only,
                required_roles=["viewer"],
                surfaces=[ToolSurface.api],
            ),
            handler=handler,
        )
    return registry


def _runtime(
    provider: ScriptedProvider,
    registry: ToolRegistry,
    llm: _Llm,
    *,
    verifier: _Verifier | None = None,
    policy: Any = None,
) -> AgentRuntime:
    final_answer = ToolLoopFinalAnswer(
        generator=GroundedAnswerGenerator(
            llm_service=llm,  # type: ignore[arg-type]
            grounded_verifier=verifier,  # type: ignore[arg-type]
        ),
        policy_repository=_PolicyRepository(policy),  # type: ignore[arg-type]
    )
    return AgentRuntime(
        registry=registry,
        tool_loop_provider_factory=provider.factory,
        tool_loop_final_answer=final_answer,
    )


async def _seed_second_chunk(db: AsyncSession, org: UUID, user: UUID) -> None:
    await seed_cited_chunk(
        db,
        organization_id=org,
        user_id=user,
        document_id=DOC_2,
        chunk_id=CHUNK_2,
        text="Doc 2: remote work is allowed three days a week.",
    )


@pytest.mark.asyncio
async def test_one_grounded_answer_is_verified_without_a_new_generation(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    llm = _Llm(_llm_result("unused"))
    provider = ScriptedProvider(
        [tool_calls(("answer_from_context", {"question": "q"})), final("Model memory text.")]
    )
    result = await _runtime(provider, _registry(), llm).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.outcome is not None
    assert result.outcome.answer == "Two days a week."
    assert "Model memory" not in result.outcome.answer
    assert [c["chunk_id"] for c in result.outcome.citations] == [CHUNK]
    assert result.outcome.citations[0]["filename"] == "Policy.pdf"
    assert llm.prompts == []
    run = await AgentRunRepository().get_agent_run(
        db_session, agent_run_id=UUID(result.run_id), organization_id=org
    )
    assert run is not None and run.observations_json["provider_key"] == "openai"


@pytest.mark.asyncio
async def test_more_evidence_is_answered_by_one_grounded_generation(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(_llm_result("Doc A allows two days, Doc 2 three.", CHUNK, CHUNK_2))
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "q"})),
            tool_calls(("read_chunks", {"chunk_ids": [CHUNK_2]})),
            final(),
        ]
    )
    result = await _runtime(provider, _registry(read_ids=[CHUNK_2]), llm).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert result.outcome.answer == "Doc A allows two days, Doc 2 three."
    assert {c["chunk_id"] for c in result.outcome.citations} == {CHUNK, CHUNK_2}
    # Only the run's chunks reach the final prompt, inside the untrusted boundary.
    assert CHUNK_TEXT in llm.prompts[0] and "three days a week" in llm.prompts[0]
    # 3 model calls (110+110+55), the tool's usage (40), generation (220) and repair (10).
    assert result.total_tokens == 545


@pytest.mark.asyncio
async def test_fake_chunk_ids_in_the_final_generation_become_not_found(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(_llm_result("From memory.", FAKE_CHUNK))
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "q"})),
            tool_calls(("read_chunks", {"chunk_ids": [CHUNK_2]})),
            final(),
        ]
    )
    result = await _runtime(provider, _registry(read_ids=[CHUNK_2]), llm).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.outcome is not None
    assert result.outcome.not_found
    assert result.outcome.answer == NOT_FOUND_RESPONSE
    assert result.outcome.citations == []
    run = await AgentRunRepository().get_agent_run(
        db_session, agent_run_id=UUID(result.run_id), organization_id=org
    )
    assert run is not None
    assert run.outcome_json["not_found"] is True


@pytest.mark.asyncio
async def test_a_tool_answer_citing_a_fake_chunk_is_not_found(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "q"})), final()])
    result = await _runtime(
        provider, _registry(answer_citations=[FAKE_CHUNK]), _Llm(_llm_result("x"))
    ).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.outcome is not None and result.outcome.not_found
    assert result.outcome.citations == []


@pytest.mark.asyncio
async def test_unsupported_claims_are_removed_by_the_verifier(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_grounded_answer_verification", True)
    org, user, _ = subjects
    verifier = _Verifier("Two days a week.", unsupported=1)
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "q"})), final()])
    result = await _runtime(
        provider, _registry(), _Llm(_llm_result("x")), verifier=verifier
    ).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert verifier.calls == 1
    assert result.outcome is not None
    assert result.outcome.answer == "Two days a week."
    assert not result.outcome.not_found


@pytest.mark.asyncio
async def test_not_found_is_preserved_with_and_without_evidence(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    for registry, calls in (
        (_registry(answer_not_found=True), [("answer_from_context", {"question": "q"})]),
        (_registry(), [("search_documents", {"query": "x"})]),
    ):
        provider = ScriptedProvider([tool_calls(*calls), final("I know this from memory.")])
        result = await _runtime(provider, registry, _Llm(_llm_result("x"))).execute(
            session=db_session,
            principal=principal(user, org),
            request=loop_request(),
            request_id=None,
        )
        assert result.outcome is not None
        assert result.outcome.not_found
        assert result.outcome.answer == NOT_FOUND_RESPONSE


@pytest.mark.asyncio
async def test_other_organization_chunks_never_reach_the_final_prompt(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, org_b = subjects
    await seed_cited_chunk(
        db_session,
        organization_id=org_b,
        user_id=user,
        document_id=OTHER_DOC,
        chunk_id=OTHER_CHUNK,
        text=OTHER_ORG_TEXT,
    )
    llm = _Llm(_llm_result("Answer.", OTHER_CHUNK))
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "q"})),
            tool_calls(("read_chunks", {"chunk_ids": [OTHER_CHUNK]})),
            final(),
        ]
    )
    result = await _runtime(provider, _registry(read_ids=[OTHER_CHUNK]), llm).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert all(OTHER_ORG_TEXT not in prompt for prompt in llm.prompts)
    assert result.outcome is not None
    # The model cited the other organization's chunk: rejected, so not found.
    assert result.outcome.not_found
    assert OTHER_CHUNK not in str(result.outcome.model_dump())


@pytest.mark.asyncio
async def test_chunks_the_principal_may_not_cite_are_dropped(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _ = subjects

    async def _deny(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(answer_module, "filter_authorized_documents", _deny)
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "q"})), final()])
    result = await _runtime(provider, _registry(), _Llm(_llm_result("x"))).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.outcome is not None and result.outcome.not_found


@pytest.mark.asyncio
async def test_policy_post_check_refuses_the_final_answer(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    policy = SimpleNamespace(
        id="policy-1",
        is_active=True,
        citation_mode="recommended",
        min_confidence_threshold=None,
        no_answer_behavior="warn",
        grounded_verification_mode="off",
        grounded_verification_threshold=None,
        stale_source_behavior="warn",
        blocked_topics_json=[],
        allowed_topics_json=None,
        min_sources_required=3,
        disclaimer_text=None,
        disclaimer_position="prepend",
        refusal_message="Refused by policy.",
    )
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "q"})), final()])
    result = await _runtime(provider, _registry(), _Llm(_llm_result("x")), policy=policy).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.outcome is not None
    assert result.outcome.not_found
    assert result.outcome.answer == "Refused by policy."
    assert result.outcome.citations == []


@pytest.mark.asyncio
async def test_a_failed_final_generation_fails_the_run_safely(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(TransientLLMServiceError(f"provider said {PROVIDER_SECRET}"))
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "q"})),
            tool_calls(("read_chunks", {"chunk_ids": [CHUNK_2]})),
            final(),
        ]
    )
    result = await _runtime(provider, _registry(read_ids=[CHUNK_2]), llm).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "final_answer_failed"
    assert PROVIDER_SECRET not in result.model_dump_json()
    run = await AgentRunRepository().get_agent_run(
        db_session, agent_run_id=UUID(result.run_id), organization_id=org
    )
    assert run is not None
    assert PROVIDER_SECRET not in str(run.error_details_json) + str(run.error_message)


@pytest.mark.asyncio
async def test_compare_mode_answers_under_its_own_key(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(_llm_result("Doc 2 allows three days.", CHUNK_2))
    provider = ScriptedProvider(
        [
            tool_calls(("compare_documents", {"document_ids": [DOC_A, DOC_2]})),
            tool_calls(("read_chunks", {"chunk_ids": [CHUNK]})),
            final(),
        ]
    )
    result = await _runtime(provider, _registry(read_ids=[CHUNK]), llm).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request().model_copy(update={"mode": AgentRuntimeMode.compare}),
        request_id=None,
    )
    assert result.outcome is not None
    assert result.outcome.mode is AgentRuntimeMode.compare
    assert result.outcome.answer == "Doc 2 allows three days."


@pytest.mark.asyncio
async def test_a_budget_stop_verifies_the_last_answer_and_never_generates(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(_llm_result("unused"))
    builder = ToolLoopFinalAnswer(
        generator=GroundedAnswerGenerator(llm_service=llm),  # type: ignore[arg-type]
        policy_repository=_PolicyRepository(),  # type: ignore[arg-type]
    )
    evidence = RunEvidence()
    evidence.record(
        "answer_from_context", {"response": "Two days.", "citations": [_citation(CHUNK)]}
    )
    evidence.record(
        "compare_documents",
        {"comparison": "Doc 2 allows three.", "citations": [_citation(CHUNK_2, DOC_2)]},
    )
    final_answer = await builder.build(
        session=db_session,
        principal=principal(user, org),
        organization_id=org,
        question="q",
        mode=AgentRuntimeMode.answer,
        evidence=evidence,
        budget_reached=True,
    )
    assert final_answer.mode is AgentRuntimeMode.compare
    assert final_answer.output["comparison"] == "Doc 2 allows three."
    assert final_answer.output["grounding"]["source"] == "tool_answer"
    assert "debug" not in final_answer.output
    assert llm.prompts == []

    fallback_only = RunEvidence()
    fallback_only.record(
        "answer_from_context",
        {
            "response": "x",
            "citations": [_citation(CHUNK)],
            "debug": {"citation_fallback_used": True},
        },
    )
    stopped = await builder.build(
        session=db_session,
        principal=principal(user, org),
        organization_id=org,
        question="q",
        mode=AgentRuntimeMode.answer,
        evidence=fallback_only,
        budget_reached=True,
    )
    assert stopped.output["not_found"] is True
    assert stopped.output["grounding"]["reason"] == "budget_reached"
    assert llm.prompts == []
