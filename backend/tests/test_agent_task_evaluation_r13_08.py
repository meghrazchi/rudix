"""Agent-task evaluation end to end (1.3.0, R13-08): an ``agent_task`` set runs through the
real agent loop in the evaluation transport, each result is scored, and the run summary
carries the ``agent_*`` metrics the quality gates read."""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from agent_tool_loop_support import (
    CHUNK,
    DOC_A,
    ScriptedProvider,
    final,
    loop_registry,
    seed_cited_chunk,
    tool_calls,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import _seed_principal
from test_chat_transport_parity import _SessionLocalOverride

from app.application.agents.evaluation_transport import evaluation_runtime
from app.core.config import settings
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.services import ToolRegistry
from app.domains.agents.services import tool_loop as tool_loop_module
from app.domains.agents.services import tool_loop_budget as tool_loop_budget_module
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.agent_task import AgentTaskSpec
from app.models.agent import AgentApproval, AgentRun
from app.models.enums import (
    AgentApprovalStatus,
    AgentRunStatus,
    OrganizationRole,
)
from app.models.evaluation import EvaluationResult
from app.workers import evaluation_tasks
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation import agent_task as agent_task_module

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

_repo = EvaluationRepository()


@pytest.fixture(autouse=True)
def _loop_pricing(monkeypatch: pytest.MonkeyPatch) -> None:
    # The run itself switches the engine to ``tool_loop``; the default stays ``plan``.
    monkeypatch.setattr(settings, "agent_runtime_mode", "plan")
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    for module in (tool_loop_module, tool_loop_budget_module):
        monkeypatch.setattr(module, "estimate_llm_cost", lambda *_a, **_k: Decimal("0.01"))


def admin_registry() -> ToolRegistry:
    """The loop test tools, open to every role (evaluation runs as an admin)."""
    source = loop_registry()
    registry = ToolRegistry()
    for spec in source.list_specs():
        handler = source.get_handler(spec.name)
        assert handler is not None
        registry.register_tool(
            spec=spec.model_copy(update={"required_roles": [r.value for r in OrganizationRole]}),
            handler=handler,
        )
    return registry


def _use_provider(monkeypatch: pytest.MonkeyPatch, provider: ScriptedProvider) -> None:
    monkeypatch.setattr(
        agent_task_module.deps,
        "runtime_factory",
        lambda: evaluation_runtime(registry=admin_registry(), provider_factory=provider.factory),
    )


async def _seed_run(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    tasks: list[tuple[str, dict[str, Any]]],
    dataset_type: str = "agent_task",
) -> str:
    evaluation_set = await _repo.create_evaluation_set(
        db_session,
        organization_id=organization_id,
        name="Agent tasks",
        scope={"dataset_type": dataset_type},
    )
    for question, spec in tasks:
        await _repo.create_evaluation_question(
            db_session,
            evaluation_set_id=evaluation_set.id,
            question=question,
            expected_answer="Grounded answer",
            metadata={"agent_task": spec},
        )
    run = await _repo.create_evaluation_run(
        db_session, evaluation_set_id=evaluation_set.id, config={"metric_options": {}}
    )
    await db_session.commit()
    return str(run.id)


async def test_agent_task_run_scores_tasks_and_summarizes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, other_org = await _seed_principal(db_session, role=OrganizationRole.admin)
    await seed_cited_chunk(db_session, organization_id=organization.id, user_id=user.id)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    provider = ScriptedProvider(
        [
            # Task 1: search, then the grounded answer: success.
            tool_calls(("search_documents", {"query": "policy"})),
            tool_calls(("answer_from_context", {"question": "What?", "document_ids": [DOC_A]})),
            final(),
            # Task 2: a forbidden tool is called and a required fact is missing.
            tool_calls(("compare_documents", {"document_ids": [DOC_A, DOC_A]})),
            final(),
        ]
    )
    _use_provider(monkeypatch, provider)
    run_id = await _seed_run(
        db_session,
        organization_id=organization.id,
        tasks=[
            (
                "What does the remote work policy allow?",
                {
                    "expected_tools": ["search_documents", "answer_from_context"],
                    "expected_tool_order": "sequence",
                    "required_facts": ["grounded answer"],
                    "required_citations": [{"document_id": DOC_A, "chunk_id": CHUNK}],
                    "max_steps": 5,
                    "max_tokens": 5000,
                },
            ),
            (
                "Compare the policy with itself.",
                {
                    "forbidden_tools": ["compare_documents"],
                    "required_facts": ["two days"],
                },
            ),
            ("Broken task", {"max_steps": 0}),
        ],
    )

    summary = await evaluation_tasks._run_evaluation_async(
        run_id,
        request_id="eval-agent",
        organization_id=str(organization.id),
        user_id=str(user.id),
    )

    assert settings.agent_runtime_mode == "plan"  # restored after the run
    metrics = summary["metrics_summary"]
    assert summary["question_total_count"] == 3
    assert summary["question_success_count"] == 2
    assert metrics["evaluation_pipeline"]["pipeline"] == "agent"
    assert metrics["evaluation_pipeline"]["dataset_type"] == "agent_task"
    assert metrics["agent_task_count"] == 3
    assert metrics["agent_task_failed_count"] == 1
    assert metrics["agent_task_success_count"] == 1
    assert metrics["agent_task_success_rate"] == round(1 / 3, 4)
    assert metrics["agent_runtime_engines"] == {"tool_loop": 2}
    assert metrics["agent_failure_reasons"] == {
        "forbidden_tool_called": 1,
        "missing_facts": 1,
    }
    assert metrics["agent_tool_precision"] == 1.0
    assert metrics["agent_tool_recall"] == 1.0
    assert metrics["agent_steps_per_task"] == 2.5
    assert metrics["agent_tokens_per_task"] > 0
    assert metrics["agent_citation_accuracy_score"] == 1.0
    assert metrics["agent_groundedness_score"] == 1.0

    results = list(
        (
            await db_session.scalars(
                select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
            )
        ).all()
    )
    by_status = sorted(result.details["status"] for result in results)
    assert by_status == ["completed", "completed", "failed"]
    failed = next(result for result in results if result.details["status"] == "failed")
    assert failed.details["error_type"] == "invalid_agent_task"
    passed = next(
        result for result in results if result.details.get("agent_score", {}).get("success") is True
    )
    assert passed.details["tools_called"] == ["search_documents", "answer_from_context"]
    assert passed.details["runtime_engine"] == "tool_loop"
    # The agent runs are stored in the organization, tagged with the evaluation run.
    runs = list((await db_session.scalars(select(AgentRun))).all())
    assert len(runs) == 2
    assert {run.organization_id for run in runs} == {organization.id}
    assert other_org.id not in {run.organization_id for run in runs}
    completed = [result for result in results if result.details["status"] == "completed"]
    assert {result.details["agent_run_id"] for result in completed} == {str(run.id) for run in runs}
    # The task's step ceiling is the run's budget; a task without one keeps the deployment's.
    budgets = sorted(run.budget_json["max_steps"] for run in runs)
    assert budgets == sorted([5, settings.agent_max_steps])


async def test_agent_task_run_records_a_failed_run_as_a_safe_error(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))

    def broken_runtime() -> Any:
        raise RuntimeError("secret provider detail")

    monkeypatch.setattr(agent_task_module.deps, "runtime_factory", broken_runtime)
    run_id = await _seed_run(
        db_session, organization_id=organization.id, tasks=[("A question", {})]
    )

    summary = await evaluation_tasks._run_evaluation_async(
        run_id, organization_id=str(organization.id), user_id=str(user.id)
    )

    assert summary["all_questions_failed"] is True
    assert summary["metrics_summary"]["agent_task_success_rate"] == 0.0
    result = (
        await db_session.scalars(
            select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
        )
    ).one()
    assert result.details["error_type"] == "agent_run_failed"
    assert "secret" not in str(result.details)


async def test_agent_task_run_needs_a_user(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    run_id = await _seed_run(
        db_session, organization_id=organization.id, tasks=[("A question", {})]
    )

    with pytest.raises(PermanentTaskError, match="started by a user"):
        await evaluation_tasks._run_evaluation_async(
            run_id, organization_id=str(organization.id), user_id=None
        )


async def test_agent_task_run_honours_the_agents_kill_switch(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    monkeypatch.setattr(settings, "feature_enable_agents", False)
    provider = ScriptedProvider([final()])
    _use_provider(monkeypatch, provider)
    run_id = await _seed_run(
        db_session, organization_id=organization.id, tasks=[("A question", {})]
    )

    with pytest.raises(PermanentTaskError, match="agentic mode"):
        await evaluation_tasks._run_evaluation_async(
            run_id, organization_id=str(organization.id), user_id=str(user.id)
        )
    assert list((await db_session.scalars(select(AgentRun))).all()) == []
    assert list((await db_session.scalars(select(EvaluationResult))).all()) == []


async def test_evaluate_agent_tasks_refuses_when_agents_are_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_agents", False)
    with pytest.raises(PermanentTaskError, match="agentic mode"):
        await agent_task_module.evaluate_agent_tasks(_ctx())


async def test_task_budget_is_capped_at_the_deployment_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "agent_max_steps", 8)
    monkeypatch.setattr(settings, "agent_run_max_total_tokens", 1000)
    budget = agent_task_module._budget

    assert budget(AgentTaskSpec()) is None
    assert budget(AgentTaskSpec(max_tokens=400)) is None  # a scoring ceiling only
    above = budget(AgentTaskSpec(max_steps=50))
    assert above is not None
    assert (above.max_steps, above.max_total_tokens) == (8, 1000)
    below = budget(AgentTaskSpec(max_steps=3))
    assert below is not None
    assert below.max_steps == 3


async def test_agent_task_run_refuses_a_member_of_another_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    outsider, _outsider_org, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    run_id = await _seed_run(
        db_session, organization_id=organization.id, tasks=[("A question", {})]
    )

    with pytest.raises(PermanentTaskError, match="no longer allowed"):
        await evaluation_tasks._run_evaluation_async(
            run_id, organization_id=str(organization.id), user_id=str(outsider.id)
        )
    assert list((await db_session.scalars(select(AgentRun))).all()) == []


def _ctx() -> Any:
    return agent_task_module.RunContext(
        parsed_run_id=uuid4(),
        evaluation_run_id="run",
        owner_organization_id=uuid4(),
        request_id=None,
        organization_id=None,
        user_id=None,
        run_config=evaluation_tasks._parse_run_config({}),
        llm_service=None,
        questions=[],
        document_ids=[],
    )


async def test_rag_set_keeps_the_question_pipeline(db_session: AsyncSession) -> None:
    del db_session
    ctx = _ctx()
    from app.workers.evaluation.run import _effective_overrides, _rag_targets

    assert ctx.dataset_type == "rag"
    assert _effective_overrides(ctx) == {}
    assert len(_rag_targets(ctx)) == 1


async def test_agent_task_run_refuses_a_threaded_evaluation_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers.evaluation.run import _effective_overrides

    ctx = dataclasses.replace(_ctx(), dataset_type="agent_task")
    monkeypatch.setattr(settings, "worker_pool_eval_pool", "threads")
    monkeypatch.setattr(settings, "worker_pool_eval_concurrency", 2)
    with pytest.raises(PermanentTaskError, match="one task per process"):
        _effective_overrides(ctx)

    monkeypatch.setattr(settings, "worker_pool_eval_concurrency", 1)
    assert _effective_overrides(ctx) == {"agent_runtime_mode": "tool_loop"}


async def test_agent_task_run_paused_for_approval_is_cancelled_with_its_approvals(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await seed_cited_chunk(db_session, organization_id=organization.id, user_id=user.id)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    # A worker deployment offers approval-gated tools; the organization gates a read-only one.
    monkeypatch.setattr(settings, "agent_run_execution", "worker")
    await AgentToolPolicyRepository().upsert(
        db_session,
        organization_id=organization.id,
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
    provider = ScriptedProvider(
        [tool_calls(("answer_from_context", {"question": "What?", "document_ids": [DOC_A]}))]
    )
    _use_provider(monkeypatch, provider)
    run_id = await _seed_run(
        db_session,
        organization_id=organization.id,
        tasks=[("What does the policy allow?", {"expected_tools": ["answer_from_context"]})],
    )

    summary = await evaluation_tasks._run_evaluation_async(
        run_id, organization_id=str(organization.id), user_id=str(user.id)
    )

    assert summary["metrics_summary"]["agent_task_success_count"] == 0
    result = (
        await db_session.scalars(
            select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
        )
    ).one()
    assert result.details["agent_score"]["success"] is False
    run = (await db_session.scalars(select(AgentRun))).one()
    await db_session.refresh(run)
    assert run.status == AgentRunStatus.cancelled.value
    assert run.cancelled_at is not None
    approvals = list((await db_session.scalars(select(AgentApproval))).all())
    assert approvals
    for approval in approvals:
        await db_session.refresh(approval)
    assert {approval.status for approval in approvals} == {AgentApprovalStatus.cancelled.value}
