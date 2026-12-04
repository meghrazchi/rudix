"""Worker resume of ``tool_loop`` runs (R13-01)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agent_tool_loop_support import CHUNK, seed_cited_chunk
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import (
    AgentRuntimeEngine,
    AgentRuntimeMode,
    AgentRuntimeRequest,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentRuntime, ToolRegistry
from app.domains.agents.services import tool_loop as tool_loop_module
from app.domains.agents.services import tool_loop_budget as tool_loop_budget_module
from app.domains.agents.services.run_stream import NullRunEvents
from app.domains.agents.services.tool_loop_resume import (
    is_tool_loop_planning,
    restore_tool_loop_state,
)
from app.domains.agents.services.tool_loop_setup import (
    EngineSetup,
)
from app.domains.ai.providers.protocols import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ProviderToolCall,
)
from app.models import Organization, User
from app.models.enums import AgentRunStatus, AgentStepStatus

DOC = "11111111-1111-1111-1111-111111111111"


def _spec(name: str, **overrides: Any) -> ToolSpec:
    values: dict[str, Any] = {
        "name": name,
        "description": f"Tool {name} for selection tests.",
        "capability": "documents.read",
        "effect_policy": ToolEffectPolicy.read_only,
        "required_roles": ["viewer"],
        "surfaces": [ToolSurface.api],
    }
    values.update(overrides)
    return ToolSpec(**values)


# --- resume ------------------------------------------------------------------------------


def _step(sequence: int, status: str, tool: str, **extra: Any) -> Any:
    return SimpleNamespace(
        id=uuid4(),
        sequence=sequence,
        status=status,
        inputs_json={"tool_name": tool},
        outputs_json=extra.get("outputs", {}),
        metrics_json=extra.get("metrics", {}),
        duration_ms=extra.get("duration_ms", 5),
    )


def test_restore_tool_loop_state_counts_steps_and_keeps_the_grounded_output() -> None:
    run = SimpleNamespace(
        observations_json={"mode": "bogus"}, costs_json=None, usage_ledger_json=None
    )
    planning = SimpleNamespace(observation_json=None, outputs_json={"runtime_engine": "tool_loop"})
    request = AgentRuntimeRequest(objective="Answer it", document_ids=[DOC])
    steps = [
        _step(
            1,
            "completed",
            "answer_from_context",
            outputs={"response": "A"},
            metrics={"total_tokens": 300, "total_cost_usd": "0.02"},
        ),
        _step(2, "failed", "search_documents"),
        _step(3, "completed", "search_documents", metrics={"total_cost_usd": "bad"}),
    ]
    context, tool, output, next_sequence = restore_tool_loop_state(
        run=run,
        request=request,
        planning=planning,
        steps=steps,  # type: ignore[arg-type]
    )
    assert is_tool_loop_planning(planning)  # type: ignore[arg-type]
    assert not is_tool_loop_planning(SimpleNamespace(outputs_json=None))  # type: ignore[arg-type]
    assert context.mode is AgentRuntimeMode.answer
    assert context.selected_document_ids == [DOC]
    assert (context.steps_executed, context.tool_calls_executed, context.model_calls) == (2, 3, 3)
    assert context.total_tokens == 300
    assert context.total_cost_usd == Decimal("0.02")
    assert tool == "answer_from_context" and output == {"response": "A"}
    assert next_sequence == 4


@pytest.mark.parametrize(
    ("costs", "tokens", "cost"),
    [
        # Running totals include a model call whose step never completed: they win.
        ({"total_tokens": 450, "total_cost_usd": "0.05"}, 450, Decimal("0.05")),
        # Older or smaller totals never lower the completed steps' metrics.
        ({"total_tokens": 100, "total_cost_usd": "0.01"}, 300, Decimal("0.02")),
        ({"total_tokens": "bad", "total_cost_usd": "bad"}, 300, Decimal("0.02")),
        ({"total_tokens": -5}, 300, Decimal("0.02")),
    ],
)
def test_restore_tool_loop_state_keeps_the_larger_of_run_and_step_usage(
    costs: dict[str, Any], tokens: int, cost: Decimal
) -> None:
    run = SimpleNamespace(
        observations_json={"mode": "answer"}, costs_json=costs, usage_ledger_json=None
    )
    planning = SimpleNamespace(observation_json=None, outputs_json={})
    step = _step(
        1,
        "completed",
        "search_documents",
        metrics={"total_tokens": 300, "total_cost_usd": "0.02"},
    )
    context, *_ = restore_tool_loop_state(
        run=run,  # type: ignore[arg-type]
        request=AgentRuntimeRequest(objective="Answer it"),
        planning=planning,  # type: ignore[arg-type]
        steps=[step],  # type: ignore[arg-type]
    )
    assert context.total_tokens == tokens
    assert context.total_cost_usd == cost


@pytest.mark.asyncio
async def test_worker_resume_of_a_tool_loop_run_continues_after_the_steps_taken(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    for module in (tool_loop_module, tool_loop_budget_module):
        monkeypatch.setattr(module, "estimate_llm_cost", lambda *_a, **_k: Decimal("0"))
    org = Organization(name="Resume Loop Org", slug="resume-loop-org")
    db_session.add(org)
    await db_session.flush()
    user = User(organization_id=org.id, external_auth_id="resume-loop", email="rl@example.com")
    db_session.add(user)
    await db_session.flush()
    await seed_cited_chunk(db_session, organization_id=org.id, user_id=user.id)

    async def _answer(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call, principal
        return {"response": "Fresh answer", "not_found": False, "citations": [{"chunk_id": CHUNK}]}

    registry = ToolRegistry()
    registry.register_tool(spec=_spec("answer_from_context"), handler=_answer)
    requests: list[ChatCompletionRequest] = []
    responses = [
        ChatCompletionResponse(
            content="",
            model="m",
            prompt_tokens=10,
            completion_tokens=1,
            total_tokens=11,
            latency_ms=1,
            tool_calls=(
                ProviderToolCall(id="c", name="answer_from_context", arguments='{"question":"q"}'),
            ),
        ),
        ChatCompletionResponse(
            content="ok",
            model="m",
            prompt_tokens=5,
            completion_tokens=1,
            total_tokens=6,
            latency_ms=1,
        ),
    ]

    class _Provider:
        async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
            requests.append(request)
            return responses.pop(0)

    runtime = AgentRuntime(
        registry=registry, tool_loop_provider_factory=lambda ctx, key: _Provider()
    )
    repository = AgentRunRepository()
    run = await repository.create_agent_run(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        status=AgentRunStatus.running.value,
        surface="api",
        objective="Answer it",
        max_steps=12,
        max_parallel_tool_calls=4,
        budget={},
        observations={"mode": "answer"},
        started_at=datetime.now(tz=UTC),
    )
    setup = EngineSetup(
        engine=AgentRuntimeEngine.tool_loop,
        fallback_reason=None,
        provider_key="openai",
        model="m",
        tool_names=("answer_from_context",),
    )
    for sequence, status, outputs in (
        (0, AgentStepStatus.completed.value, setup.planning_outputs()),
        (1, AgentStepStatus.completed.value, {"response": "Old answer"}),
        (2, AgentStepStatus.running.value, {}),
    ):
        await repository.create_agent_step(
            db_session,
            agent_run_id=run.id,
            organization_id=org.id,
            user_id=user.id,
            sequence=sequence,
            step_name="plan" if sequence == 0 else f"tool_loop_{sequence}",
            status=status,
            inputs={"tool_name": "answer_from_context"} if sequence else {"objective": "x"},
            outputs=outputs,
            started_at=datetime.now(tz=UTC),
        )

    async def _checkpoint() -> None:
        return None

    principal = AuthenticatedPrincipal(
        user_id=str(user.id),
        organization_id=str(org.id),
        email=None,
        roles=["viewer"],
        auth_provider="app",
    )
    result = await runtime.execute_queued(
        session=db_session,
        principal=principal,
        run=run,
        request=AgentRuntimeRequest(objective="Answer it", question="q"),
        request_id=None,
        checkpoint=_checkpoint,
        events=NullRunEvents(),
    )

    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert result.outcome.answer == "Fresh answer"
    steps = await repository.list_agent_steps(
        db_session, agent_run_id=run.id, organization_id=org.id
    )
    by_sequence = {step.sequence: step for step in steps}
    assert by_sequence[2].status == AgentStepStatus.failed.value
    assert by_sequence[2].error_details_json == {"code": "interrupted"}
    assert by_sequence[3].status == AgentStepStatus.completed.value
    assert len(requests) == 2
