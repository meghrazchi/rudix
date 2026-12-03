"""Approvals and side effects inside the ``tool_loop`` (R13-05): an organization override
that requires approval pauses the run, the approved call runs first after a resume, and a
model-chosen call never reuses an approval."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agent_tool_loop_support import (
    ScriptedProvider,
    final,
    loop_registry,
    loop_request,
    loop_runtime,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    run_steps,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
    tool_payload,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import (
    AgentRuntimeRequest,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services.run_stream import NullRunEvents
from app.domains.agents.services.tool_loop_resume import approved_pending_call
from app.domains.agents.services.tool_loop_step import _tool_call
from app.models.enums import AgentApprovalStatus, AgentRunStatus, AgentStepStatus

pytestmark = pytest.mark.usefixtures("tool_loop_mode", "worker_execution")


@pytest.fixture
def worker_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only a worker resumes a run paused for an approval; inline runs never offer such tools.
    monkeypatch.setattr(settings, "agent_run_execution", "worker")


ANSWER = ("answer_from_context", {"question": "What?"})


async def _require_approval(db: AsyncSession, organization_id: UUID) -> None:
    await AgentToolPolicyRepository().upsert(
        db,
        organization_id=organization_id,
        tool_name="answer_from_context",
        updated_by_user_id=None,
        enabled=True,
        approval_required=True,
        required_roles=None,
        max_calls_per_run=None,
        max_input_bytes=None,
        max_output_bytes=None,
        timeout_ms=None,
        max_retry_attempts=None,
    )


async def _checkpoint() -> None:
    return None


@pytest.mark.asyncio
async def test_an_approval_override_pauses_the_loop_and_the_approved_call_resumes_it(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, other_org = subjects
    await _require_approval(db_session, org)
    seen: list[ToolCall] = []
    provider = ScriptedProvider([tool_calls(ANSWER)])
    runtime = loop_runtime(provider, loop_registry(seen=seen))
    paused = await runtime.execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert paused.status == AgentRunStatus.waiting_approval.value
    assert paused.error is not None and paused.error.code == "approval_required"
    approval_id = paused.error.details["approval_id"]
    assert seen == []

    repository = AgentRunRepository()
    run_id = UUID(paused.run_id)
    await repository.update_agent_approval(
        db_session,
        approval_id=UUID(approval_id),
        organization_id=org,
        agent_run_id=run_id,
        status=AgentApprovalStatus.approved.value,
    )
    run = await repository.get_agent_run(db_session, agent_run_id=run_id, organization_id=org)
    assert run is not None
    resumed_provider = ScriptedProvider([final()])
    runtime._tool_loop_provider_factory = resumed_provider.factory
    result = await runtime.execute_queued(
        session=db_session,
        principal=principal(user, org),
        run=run,
        request=loop_request(approval_ids={"answer_from_context": approval_id}),
        request_id=None,
        checkpoint=_checkpoint,
        events=NullRunEvents(),
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None and result.outcome.answer == "Grounded answer"
    # The approved call ran once, with its approval, before the first model call.
    assert [call.approval_id for call in seen] == [approval_id]
    first = resumed_provider.requests[0].messages
    assert first[1].role == "assistant" and first[1].tool_calls[0].name == "answer_from_context"
    assert tool_payload(first[2])["response"] == "Grounded answer"
    steps = {step.sequence: step for step in await run_steps(db_session, paused.run_id, org)}
    # The waiting step row was reused, never interrupted or written twice.
    assert steps[1].status == AgentStepStatus.completed.value
    assert sorted(steps) == [0, 1]

    # Another organization has no override: its runs do not pause.
    other = ScriptedProvider([tool_calls(ANSWER), final()])
    other_result = await loop_runtime(other, loop_registry()).execute(
        session=db_session, principal=principal(user, other_org), request=loop_request()
    )
    assert other_result.status == AgentRunStatus.completed.value


@pytest.mark.asyncio
async def test_a_model_chosen_call_never_reuses_an_approval(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(ANSWER)])
    result = await loop_runtime(provider, loop_registry(answer_approval=True)).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(approval_ids={"answer_from_context": str(uuid4())}),
    )
    assert result.status == AgentRunStatus.waiting_approval.value
    assert result.error is not None
    approval = await AgentRunRepository().get_agent_approval(
        db_session,
        approval_id=UUID(result.error.details["approval_id"]),
        organization_id=org,
        agent_run_id=UUID(result.run_id),
    )
    assert approval is not None and approval.status == AgentApprovalStatus.pending.value


def _step(sequence: int, status: str, inputs: dict[str, Any]) -> Any:
    return SimpleNamespace(sequence=sequence, status=status, inputs_json=inputs)


def test_approved_pending_call_picks_the_waiting_step_with_an_approval() -> None:
    waiting = AgentStepStatus.waiting_approval.value
    request = AgentRuntimeRequest(objective="Answer it", approval_ids={"answer_from_context": "a1"})
    done = _step(1, "completed", {"tool_name": "answer_from_context"})
    assert approved_pending_call([done], request) == (None, None)
    no_approval = _step(2, waiting, {"tool_name": "search_documents"})
    assert approved_pending_call([done, no_approval], request) == (None, None)
    odd = _step(3, waiting, {"tool_name": "answer_from_context", "arguments": "x"})
    step, pending = approved_pending_call([done, odd], request)
    assert step is odd
    assert pending is not None
    assert (pending.sequence, pending.tool_name, pending.approval_id) == (
        3,
        "answer_from_context",
        "a1",
    )
    assert pending.arguments == {}
    with_args = _step(4, waiting, {"tool_name": "answer_from_context", "arguments": {"q": 1}})
    assert approved_pending_call([with_args], request)[1].arguments == {"q": 1}  # type: ignore[union-attr]


def test_side_effect_calls_carry_a_per_step_idempotency_key() -> None:
    registry = loop_registry()
    registry.register_tool(
        spec=ToolSpec(
            name="documents.reindex",
            description="Queue a reindex for the loop tests.",
            capability="documents.reindex",
            effect_policy=ToolEffectPolicy.side_effect,
            required_roles=["viewer"],
            surfaces=[ToolSurface.api],
        ),
        handler=lambda call, principal: {},
    )
    run_id, org, user = uuid4(), uuid4(), uuid4()
    rt = SimpleNamespace(_registry=registry)
    ctx = SimpleNamespace(loop=SimpleNamespace(run_id=run_id, organization_id=org, user_id=user))
    side = _tool_call(
        rt,  # type: ignore[arg-type]
        ctx,  # type: ignore[arg-type]
        name="documents.reindex",
        arguments={},
        sequence=4,
        approval_id="ap-1",
    )
    assert side.idempotency_key == f"{run_id}:4:documents.reindex"
    assert side.approval_id == "ap-1"
    read = _tool_call(
        rt,  # type: ignore[arg-type]
        ctx,  # type: ignore[arg-type]
        name="search_documents",
        arguments={},
        sequence=5,
        approval_id=None,
    )
    assert read.idempotency_key is None


@pytest.mark.asyncio
async def test_a_pending_call_whose_approval_is_no_longer_active_fails_the_run(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    seen: list[ToolCall] = []
    runtime = loop_runtime(
        ScriptedProvider([tool_calls(ANSWER)]), loop_registry(answer_approval=True, seen=seen)
    )
    paused = await runtime.execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert paused.error is not None
    approval_id = paused.error.details["approval_id"]
    repository = AgentRunRepository()
    run_id = UUID(paused.run_id)
    await repository.update_agent_approval(
        db_session,
        approval_id=UUID(approval_id),
        organization_id=org,
        agent_run_id=run_id,
        status=AgentApprovalStatus.rejected.value,
    )
    run = await repository.get_agent_run(db_session, agent_run_id=run_id, organization_id=org)
    assert run is not None
    resumed_provider = ScriptedProvider([final()])
    runtime._tool_loop_provider_factory = resumed_provider.factory
    result = await runtime.execute_queued(
        session=db_session,
        principal=principal(user, org),
        run=run,
        request=loop_request(approval_ids={"answer_from_context": approval_id}),
        request_id=None,
        checkpoint=_checkpoint,
        events=NullRunEvents(),
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "authorization_failed"
    assert result.error.message == "Tool call is not authorized."
    assert seen == [] and resumed_provider.requests == []
