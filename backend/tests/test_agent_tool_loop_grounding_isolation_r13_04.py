"""Grounding and final answer of ``tool_loop`` runs (R13-04), isolation and policy: other
organizations' chunks and chunks the principal may not cite never reach the prompt, the AI
response policy post-check applies, and a failed final generation fails the run safely."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_grounding_support import (
    CHUNK_2,
    OTHER_CHUNK,
    OTHER_DOC,
    OTHER_ORG_TEXT,
    PROVIDER_SECRET,
    _Llm,
    _llm_result,
    _registry,
    _runtime,
    _seed_second_chunk,
)
from agent_tool_loop_support import (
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

from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.services import tool_loop_answer as answer_module
from app.domains.chat.services.llm_service import TransientLLMServiceError
from app.models.enums import AgentRunStatus

pytestmark = [pytest.mark.usefixtures("tool_loop_mode"), pytest.mark.isolation]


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
