"""Grounding and final answer of ``tool_loop`` runs (R13-04), generation and verification:
the answer goes through the chat pipeline's grounded generation and verification, fed only
with chunks the run retrieved; fake chunk IDs are rejected, unsupported claims removed, and
not-found preserved."""

from __future__ import annotations

from uuid import UUID

import pytest
from agent_tool_loop_grounding_support import (
    CHUNK_2,
    DOC_2,
    FAKE_CHUNK,
    _citation,
    _Llm,
    _llm_result,
    _PolicyRepository,
    _registry,
    _runtime,
    _seed_second_chunk,
    _Verifier,
)
from agent_tool_loop_support import (
    CHUNK,
    CHUNK_TEXT,
    DOC_A,
    ScriptedProvider,
    final,
    loop_request,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import AgentRuntimeMode
from app.domains.agents.services.tool_loop_answer import (
    NOT_FOUND_RESPONSE,
    ToolLoopFinalAnswer,
)
from app.domains.agents.services.tool_loop_evidence import RunEvidence
from app.domains.chat.services.grounded_generation import GroundedAnswerGenerator
from app.models.enums import AgentRunStatus

pytestmark = [pytest.mark.usefixtures("tool_loop_mode"), pytest.mark.isolation]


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
    # The tool answer has no markers; its words are found in the source.
    assert [s.model_dump() for s in result.outcome.sentence_sources or []] == [
        {"start": 0, "end": 16, "citation_numbers": [1]}
    ]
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
