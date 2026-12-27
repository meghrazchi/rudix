"""The final answer of a ``tool_loop`` run (R13-04) stays inside the run's token and cost
caps and its runtime budget, and a database error while it is built still fails the run
safely."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from time import perf_counter
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_grounding_support import (
    CHUNK_2,
    _Llm,
    _llm_result,
    _registry,
    _runtime,
    _seed_second_chunk,
)
from agent_tool_loop_support import (
    CHUNK,
    ScriptedProvider,
    final,
    loop_request,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import AgentBudgetConfig
from app.domains.agents.services.tool_loop_answer import NOT_FOUND_RESPONSE
from app.domains.agents.services.tool_loop_finish import final_answer_timeout_ms
from app.domains.documents.repositories.chunk_reads import ChunkReadRepository
from app.models.enums import AgentRunStatus

pytestmark = [pytest.mark.usefixtures("tool_loop_mode"), pytest.mark.isolation]

ANSWER_AND_READ = [
    tool_calls(("answer_from_context", {"question": "q"})),
    tool_calls(("read_chunks", {"chunk_ids": [CHUNK_2]})),
    final(),
]


@pytest.mark.asyncio
async def test_a_final_generation_over_the_token_cap_verifies_the_last_answer(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The estimate counts one passage size per chunk; fixed here, so the default can change.
    monkeypatch.setattr(settings, "chunk_size_tokens", 700)
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(_llm_result("unused", CHUNK, CHUNK_2))
    # Enough for the three loop calls, not for a generation over two chunks.
    budget = AgentBudgetConfig(max_total_tokens=2400)
    provider = ScriptedProvider(list(ANSWER_AND_READ))
    result = await _runtime(provider, _registry(read_ids=[CHUNK_2]), llm).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=budget),
        request_id=None,
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    # The loop ran to its end; the cap was reached by the final generation's estimate.
    assert provider.responses == [] and len(provider.requests) == 3
    assert result.outcome.budget_reached == "tokens"
    assert result.outcome.answer == "Two days a week."
    assert llm.prompts == []
    assert result.total_tokens <= 2400


@pytest.mark.asyncio
async def test_a_final_generation_over_the_cost_cap_without_an_answer_is_not_found(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    llm = _Llm(_llm_result("unused", CHUNK_2))
    provider = ScriptedProvider([tool_calls(("read_chunks", {"chunk_ids": [CHUNK_2]})), final()])
    # Each model call is priced at 0.01: two loop calls fit, a third (the final) does not.
    budget = AgentBudgetConfig(max_total_cost_usd=Decimal("0.025"))
    result = await _runtime(provider, _registry(read_ids=[CHUNK_2]), llm).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=budget),
        request_id=None,
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert provider.responses == [] and len(provider.requests) == 2
    assert result.outcome.budget_reached == "cost"
    assert result.outcome.not_found
    assert result.outcome.answer == NOT_FOUND_RESPONSE
    assert llm.prompts == []


@pytest.mark.asyncio
async def test_a_database_error_in_the_final_answer_fails_the_run_safely(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)

    async def _broken(self: Any, session: AsyncSession, **_kwargs: Any) -> Any:
        await session.execute(text("SELECT secret_column FROM missing_final_answer_table"))

    monkeypatch.setattr(ChunkReadRepository, "get_chunks_with_documents", _broken)
    result = await _runtime(
        ScriptedProvider(list(ANSWER_AND_READ)),
        _registry(read_ids=[CHUNK_2]),
        _Llm(_llm_result("unused")),
    ).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "final_answer_failed"
    assert result.error.details == {}
    assert "missing_final_answer_table" not in result.model_dump_json()
    run = await AgentRunRepository().get_agent_run(
        db_session, agent_run_id=UUID(result.run_id), organization_id=org
    )
    assert run is not None
    assert run.status == AgentRunStatus.failed.value
    assert run.error_details_json["code"] == "final_answer_failed"


class _HangingLlm(_Llm):
    async def generate_answer(self, **kwargs: Any) -> Any:
        self.prompts.append(str(kwargs["prompt"]))
        await asyncio.sleep(30)
        raise AssertionError("unreachable")  # pragma: no cover


@pytest.mark.asyncio
async def test_a_final_answer_outliving_the_runtime_budget_stops_the_run(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    monkeypatch.setattr(settings, "agent_tool_timeout_ms", 100)
    llm = _HangingLlm(_llm_result("unused"))
    started = perf_counter()
    result = await _runtime(
        ScriptedProvider(list(ANSWER_AND_READ)), _registry(read_ids=[CHUNK_2]), llm
    ).execute(
        session=db_session,
        principal=principal(user, org),
        # Long enough for a busy machine to reach the final answer, which then never ends.
        request=loop_request(budget=AgentBudgetConfig(max_runtime_ms=3000)),
        request_id=None,
    )
    assert len(llm.prompts) == 1
    assert perf_counter() - started < 15
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "budget_exceeded"
    assert result.error.details == {"budget": "runtime"}


def test_the_final_answer_gets_at_least_the_tool_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "agent_tool_timeout_ms", 8000)
    ctx = SimpleNamespace(
        budget=AgentBudgetConfig(max_runtime_ms=60_000),
        loop=SimpleNamespace(elapsed_ms=lambda: 59_000),
    )
    assert final_answer_timeout_ms(ctx) == 8000  # type: ignore[arg-type]
    ctx.loop = SimpleNamespace(elapsed_ms=lambda: 10_000)
    assert final_answer_timeout_ms(ctx) == 50_000  # type: ignore[arg-type]
    ctx.loop = SimpleNamespace(elapsed_ms=lambda: 90_000)
    assert final_answer_timeout_ms(ctx) == 8000  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_provider_timeout_in_the_final_answer_is_final_answer_failed(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    await _seed_second_chunk(db_session, org, user)
    result = await _runtime(
        ScriptedProvider(list(ANSWER_AND_READ)),
        _registry(read_ids=[CHUNK_2]),
        _Llm(TimeoutError("read timed out")),
    ).execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "final_answer_failed"
