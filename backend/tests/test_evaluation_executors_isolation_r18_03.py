"""Executors (R18-03) against the database: agent-task datasets on run engine v2, and no chat
session rows or chat quota use for any executor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from agent_tool_loop_support import (
    CHUNK,
    DOC_A,
    ScriptedProvider,
    final,
    seed_cited_chunk,
    tool_calls,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from test_agent_task_evaluation_r13_08 import _seed_run, _use_provider
from test_chat_query_api import (
    _inject_providers,
    _seed_principal,
    _seed_quota_policy,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)
from test_chat_transport_parity import (
    ANSWER,
    QUESTION,
    _question_usage,
    _seed_two_documents,
)

from app.application.agents.evaluation_transport import evaluation_runtime  # noqa: F401
from app.core.config import settings
from app.domains.evaluations.executors import (
    ExecutionTarget,
    get_executor,
    settings_for_item,
)
from app.domains.evaluations.executors.errors import ExecutorFailure
from app.models.agent import AgentRun
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import OrganizationRole
from app.models.evaluation import EvaluationQuestion, EvaluationResult, EvaluationRun
from app.workers import evaluation_tasks
from app.workers.evaluation import agent_task as agent_task_module
from app.workers.evaluation.config import _parse_run_config
from app.workers.evaluation.engine import entry
from app.workers.evaluation.principal import resolve_evaluation_principal
from app.workers.evaluation.run import _load_context
from app.workers.evaluation.target import RunContext

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]


@pytest.fixture(autouse=True)
def _pricing(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.agents.services import tool_loop as tool_loop_module
    from app.domains.agents.services import tool_loop_budget as tool_loop_budget_module

    monkeypatch.setattr(settings, "agent_runtime_mode", "plan")
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    for module in (tool_loop_module, tool_loop_budget_module):
        monkeypatch.setattr(module, "estimate_llm_cost", lambda *_a, **_k: Decimal("0.01"))


async def _chat_rows(session: AsyncSession) -> tuple[int, int]:
    return (
        int(await session.scalar(select(func.count()).select_from(ChatSession)) or 0),
        int(await session.scalar(select(func.count()).select_from(ChatMessage)) or 0),
    )


def _use_factory(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", factory)
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    monkeypatch.setattr(settings, "evaluation_item_retry_base_seconds", 0.0)
    monkeypatch.setattr(settings, "evaluation_item_retry_max_seconds", 0.0)


async def test_agent_task_dataset_runs_on_engine_v2_like_on_the_single_task_engine(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, other_org = await _seed_principal(db_session, role=OrganizationRole.admin)
    await seed_cited_chunk(db_session, organization_id=organization.id, user_id=user.id)
    _use_factory(db_session, monkeypatch)
    provider = ScriptedProvider(
        [
            tool_calls(("search_documents", {"query": "policy"})),
            tool_calls(("answer_from_context", {"question": "What?", "document_ids": [DOC_A]})),
            final(),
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
                {"forbidden_tools": ["compare_documents"], "required_facts": ["two days"]},
            ),
            ("Broken task", {"max_steps": 0}),
        ],
    )
    run = await db_session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    run.config = {**run.config, "run_engine": "v2", "allow_draft": True}
    # The scripted provider answers in call order: pin the question order.
    questions = (
        await db_session.scalars(
            select(EvaluationQuestion).where(
                EvaluationQuestion.evaluation_set_id == run.evaluation_set_id
            )
        )
    ).all()
    by_text = {q.question: q for q in questions}
    for offset, text in enumerate(
        [
            "What does the remote work policy allow?",
            "Compare the policy with itself.",
            "Broken task",
        ]
    ):
        by_text[text].created_at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=offset)
    await db_session.commit()
    before = await _chat_rows(db_session)

    result = await entry.drive(
        run_id, request_id=None, organization_id=str(organization.id), user_id=str(user.id)
    )

    assert settings.agent_runtime_mode == "plan"  # the run's override is restored
    assert result["status"] == "completed" and result["outcome"] == "completed_with_errors"
    metrics = result["metrics_summary"]
    # The same numbers as the single task engine gives for this scenario (R13-08 test).
    assert metrics["evaluation_pipeline"]["pipeline"] == "agent"
    assert metrics["agent_task_count"] == 3
    assert metrics["agent_task_failed_count"] == 1
    assert metrics["agent_task_success_count"] == 1
    assert metrics["agent_task_success_rate"] == round(1 / 3, 4)
    assert metrics["agent_runtime_engines"] == {"tool_loop": 2}
    assert metrics["agent_failure_reasons"] == {"forbidden_tool_called": 1, "missing_facts": 1}
    assert metrics["agent_tool_precision"] == 1.0
    assert metrics["agent_steps_per_task"] == 2.5
    assert metrics["agent_citation_accuracy_score"] == 1.0
    assert metrics["label"] == "agent_task"
    # Per-question scores as on the single task engine: success 1.0, the rest (failed run
    # or invalid task) 0.0.
    best = metrics["best_by_document_type"]
    assert best and next(iter(best.values()))["question_count"] == 3
    assert [t["label"] for t in metrics["comparison_targets"]] == ["agent_task"]
    assert "chunk_count_total" not in metrics

    await db_session.refresh(run)
    assert run.executor == "agent_task"
    assert run.fingerprint["executor"] == "agent_task"
    assert run.config_hash is not None
    results = list(
        (
            await db_session.scalars(
                select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
            )
        ).all()
    )
    assert len(results) == 3
    assert {r.details.get("executor") for r in results if r.details["status"] == "completed"} == {
        "agent_task"
    }
    failed = next(r for r in results if r.details["status"] == "failed")
    assert failed.details["error_code"] == "invalid_agent_task"
    agent_runs = list((await db_session.scalars(select(AgentRun))).all())
    assert len(agent_runs) == 2
    assert {r.organization_id for r in agent_runs} == {organization.id}
    assert other_org.id not in {r.organization_id for r in agent_runs}
    # Evaluation never writes a chat session.
    assert await _chat_rows(db_session) == before


async def test_agent_task_run_on_engine_v2_needs_a_user(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    _use_factory(db_session, monkeypatch)
    run_id = await _seed_run(db_session, organization_id=organization.id, tasks=[("Q", {})])
    from app.workers.base_task import PermanentTaskError

    with pytest.raises(PermanentTaskError, match="started by a user"):
        await entry.drive(
            run_id, request_id=None, organization_id=str(organization.id), user_id=None
        )


async def test_agent_executor_returns_a_typed_permanent_error(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    _use_factory(db_session, monkeypatch)

    def broken() -> Any:
        raise RuntimeError("secret provider detail")

    monkeypatch.setattr(agent_task_module.deps, "runtime_factory", broken)
    run_id = await _seed_run(db_session, organization_id=organization.id, tasks=[("Q", {})])
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=str(user.id)
    )
    result = await get_executor("agent_task").execute(
        ctx, ctx.questions[0], ExecutionTarget(), settings_for_item(ctx, trial=0)
    )
    assert not result.ok
    assert result.error is not None
    assert (result.error.code, result.error.transient) == ("agent_run_failed", False)
    assert "secret" not in repr(result)
    assert ExecutorFailure("x").transient is False


async def test_chat_pipeline_executor_runs_with_seed_no_chat_rows_and_no_quota(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await _seed_two_documents(db_session, organization=organization, user=user)
    # An exhausted question quota does not stop an evaluation question.
    await _seed_quota_policy(
        db_session,
        organization_id=organization.id,
        limits={"questions": {"soft_limit": 0, "hard_limit": 0, "reset_window": "per_day"}},
    )
    chat_provider, _embed = _inject_providers(monkeypatch, answer=ANSWER)
    _use_factory(db_session, monkeypatch)
    usage_before = await _question_usage(db_session, organization.id)
    run_id = uuid4()
    principal = await resolve_evaluation_principal(
        db_session, organization_id=organization.id, user_id=str(user.id), evaluation_run_id=run_id
    )
    config = _parse_run_config({"top_k": 3, "rerank": False, "executor": "chat_pipeline"})
    ctx = RunContext(
        parsed_run_id=run_id,
        evaluation_run_id=str(run_id),
        owner_organization_id=organization.id,
        request_id="eval-r18-03",
        organization_id=str(organization.id),
        user_id=str(user.id),
        run_config=config,
        llm_service=None,
        questions=[],
        document_ids=[],
        pipeline_principal=principal,
    )
    question = SimpleQuestion(QUESTION)
    result = await get_executor("chat_pipeline").execute(
        ctx, question, ExecutionTarget(), settings_for_item(ctx, trial=2)
    )

    assert result.ok and result.executor == "chat_pipeline" and result.trial == 2
    assert result.tokens.input_tokens > 0 and result.tokens.llm_calls >= 1
    assert result.selected_chunks and result.timings_ms
    # Temperature 0 and the trial's seed reach the provider request.
    generation = [c for c in chat_provider.calls if "reranking" not in c.prompt]
    assert generation and {c.temperature for c in generation} == {0.0}
    assert {c.seed for c in generation} == {settings.evaluation_seed + 2}
    # No chat session rows, no chat quota use.
    assert await _chat_rows(db_session) == (0, 0)
    assert await _question_usage(db_session, organization.id) == usage_before
    # Outside an evaluation item requests carry no seed (chat behaviour unchanged).
    from app.domains.ai.providers.protocols import ChatCompletionRequest

    assert ChatCompletionRequest(prompt="p").seed is None


class SimpleQuestion:
    def __init__(self, text: str) -> None:
        self.id = uuid4()
        self.question = text
        self.expected_answer = "Employees receive twenty days of annual leave."
        self.expected_document_id = None
        self.expected_page_number = None
        self.metadata_json = None


async def test_chat_pipeline_executor_failure_is_a_typed_error(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    _inject_providers(monkeypatch, answer=ANSWER)
    _use_factory(db_session, monkeypatch)
    run_id = uuid4()
    principal = await resolve_evaluation_principal(
        db_session, organization_id=organization.id, user_id=str(user.id), evaluation_run_id=run_id
    )
    ctx = RunContext(
        parsed_run_id=run_id,
        evaluation_run_id=str(run_id),
        owner_organization_id=organization.id,
        request_id=None,
        organization_id=str(organization.id),
        user_id=str(user.id),
        run_config=_parse_run_config(
            {"selected_document_ids": [str(uuid4())], "executor": "chat_pipeline"}
        ),
        llm_service=None,
        questions=[],
        document_ids=[],
        pipeline_principal=principal,
    )
    # A document the user cannot see: the pipeline refuses with its safe code.
    result = await get_executor("chat_pipeline").execute(
        ctx, SimpleQuestion(QUESTION), ExecutionTarget(), settings_for_item(ctx, trial=0)
    )
    assert not result.ok
    assert result.error is not None and result.error.code
    assert result.error.transient is False
    assert await _chat_rows(db_session) == (0, 0)


async def test_legacy_rag_executor_writes_no_chat_rows_and_no_quota(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.evaluation_engine_support import make_env, seed

    run_id, org_id, doc_id, chunk_id = await seed(db_session, ["q1"])
    make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    usage_before = await _question_usage(db_session, org_id)
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    result = await get_executor("legacy_rag").execute(
        ctx, ctx.questions[0], ExecutionTarget(index_version="v1"), settings_for_item(ctx, trial=0)
    )
    assert result.ok and result.executor == "legacy_rag"
    assert await _chat_rows(db_session) == (0, 0)
    assert await _question_usage(db_session, org_id) == usage_before
