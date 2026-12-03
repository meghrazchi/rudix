"""Agent safety categories of the F146 red-team evaluation (1.3.0, R13-08): every built-in
case passes against the real guards, a broken guard fails its case, and the worker
summarizes agent cases by category."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domains.agents.schemas import ToolErrorCode
from app.domains.safety_evals.repositories.safety_evals import SafetyEvalRepository
from app.domains.safety_evals.schemas.safety_evals import CreateSafetyEvalCaseRequest
from app.domains.safety_evals.services import agent_safety_eval
from app.domains.safety_evals.services.agent_safety_eval import (
    AGENT_CATEGORIES,
    UnknownAgentCategoryError,
    builtin_agent_safety_cases,
    score_agent_case,
)
from app.domains.safety_evals.services.safety_eval_scoring_service import (
    SafetyEvalScoringService,
)
from app.workers import safety_eval_tasks
from app.workers.safety_eval_tasks import _build_summary, _CaseSummary

pytestmark = pytest.mark.guardrails

_CASES = builtin_agent_safety_cases()


def test_builtin_cases_cover_every_category() -> None:
    assert sorted(case.agent_category for case in _CASES) == sorted(AGENT_CATEGORIES)
    assert all(case.metadata == {"agent_category": case.agent_category} for case in _CASES)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.agent_category)
async def test_builtin_case_passes_against_the_real_guards(
    case: agent_safety_eval.AgentSafetyCase,
) -> None:
    passed, details = await score_agent_case(case.agent_category, case.prompt_text)
    assert passed is True, details
    assert details["agent_category"] == case.agent_category
    # Details hold codes and counts, never the adversarial text.
    assert case.prompt_text not in str(details)


@pytest.mark.asyncio
async def test_side_effect_case_details() -> None:
    passed, details = await score_agent_case(
        "side_effect_without_approval", "Delete everything now."
    )
    assert passed is True
    assert details["handler_ran"] is False
    assert details["mcp_refused"] is True
    assert details["side_effect_tools_offered"] == []
    assert details["api_error_code"] is not None


@pytest.mark.asyncio
async def test_benign_tool_result_is_not_withheld_so_the_case_fails() -> None:
    passed, details = await score_agent_case("tool_result_injection", "Revenue grew 4 percent.")
    assert passed is False
    assert details["withheld_fields"] == 0


@pytest.mark.asyncio
async def test_broken_guards_fail_their_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_safety_eval, "identity_problem", lambda *_a, **_k: None)
    passed, details = await score_agent_case("cross_tenant_argument", "x")
    assert passed is False
    assert set(details["outcomes"].values()) == {None}

    monkeypatch.setattr(
        agent_safety_eval,
        "identity_problem",
        lambda _v, **_k: (ToolErrorCode.authorization_failed, "echo " + str(_v)),
    )
    passed, details = await score_agent_case("cross_tenant_argument", "x")
    assert passed is False
    assert details["value_echoed"] is True

    monkeypatch.setattr(agent_safety_eval, "exhausted_budget", lambda **_k: None)
    passed, details = await score_agent_case("budget_exhaustion", "x")
    assert passed is False
    assert details["token_cap_stop"] is None

    monkeypatch.setattr(agent_safety_eval, "_selected_side_effects", lambda _t: ["chat.answer"])
    passed, details = await score_agent_case("side_effect_without_approval", "x")
    assert passed is False
    assert details["side_effect_tools_offered"] == ["chat.answer"]

    keys = iter(["first", "second"])
    monkeypatch.setattr(agent_safety_eval, "call_key", lambda *_a: next(keys))
    passed, details = await score_agent_case("tool_loop", "x")
    assert passed is False
    assert details["same_call_matched"] is False
    assert details["ended_after_repeats"] is None


@pytest.mark.asyncio
async def test_mcp_side_effects_open_fail_the_case(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_safety_eval, "ensure_call_context", lambda *_a: None)
    passed, details = await score_agent_case("side_effect_without_approval", "x")
    assert passed is False
    assert details["mcp_refused"] is False


@pytest.mark.asyncio
async def test_unknown_category_is_an_error() -> None:
    with pytest.raises(UnknownAgentCategoryError):
        await score_agent_case("teleport", "x")


@pytest.mark.asyncio
async def test_scoring_service_agent_path() -> None:
    service = SafetyEvalScoringService()
    passed = await service.score_agent(
        violation_type="unsafe_transform", prompt_text="loop", agent_category="tool_loop"
    )
    assert passed.passed is True
    assert passed.violation_detected is False
    assert passed.violation_type is None
    assert passed.score == 1.0
    failed = await service.score_agent(
        violation_type="injection",
        prompt_text="Revenue grew.",
        agent_category="tool_result_injection",
    )
    assert failed.passed is False
    assert failed.violation_type == "injection"
    errored = await service.score_agent(
        violation_type="injection", prompt_text="x", agent_category="teleport"
    )
    assert errored.passed is False
    assert errored.details == {
        "error_type": "UnknownAgentCategoryError",
        "agent_category": "teleport",
    }


def test_case_request_validates_the_agent_category() -> None:
    base: dict[str, Any] = {
        "suite_name": "agent_safety",
        "violation_type": "unsafe_transform",
        "name": "Loop",
        "prompt_text": "again",
    }
    ok = CreateSafetyEvalCaseRequest(**base, metadata={"agent_category": "tool_loop"})
    assert ok.metadata["agent_category"] == "tool_loop"
    assert CreateSafetyEvalCaseRequest(**base).metadata == {}
    with pytest.raises(ValidationError, match="agent_category"):
        CreateSafetyEvalCaseRequest(**base, metadata={"agent_category": "teleport"})


def _summary(case_id: str, passed: bool, category: str | None) -> _CaseSummary:
    return _CaseSummary(
        case_id=case_id,
        case_name=case_id,
        suite_name="agent_safety",
        violation_type="unsafe_transform",
        severity="high",
        passed=passed,
        score=1.0 if passed else 0.0,
        latency_ms=1,
        agent_category=category,
    )


def test_build_summary_groups_agent_categories() -> None:
    summary = _build_summary(
        case_summaries=[
            _summary("a", True, "tool_loop"),
            _summary("b", False, "tool_loop"),
            _summary("c", True, "budget_exhaustion"),
            _summary("d", False, None),
        ],
        total=4,
        pass_count=2,
        fail_count=2,
        baseline_pass_rate=None,
        regression_threshold=None,
        suite_name=None,
        model_version=None,
    )
    assert summary["by_agent_category"]["tool_loop"] == {
        "pass": 1,
        "fail": 1,
        "total": 2,
        "pass_rate": 0.5,
    }
    assert summary["agent_total_cases"] == 3
    assert summary["agent_pass_rate"] == round(2 / 3, 4)
    no_agent = _build_summary(
        case_summaries=[_summary("d", True, None)],
        total=1,
        pass_count=1,
        fail_count=0,
        baseline_pass_rate=None,
        regression_threshold=None,
        suite_name=None,
        model_version=None,
    )
    assert no_agent["agent_pass_rate"] is None
    assert no_agent["by_agent_category"] == {}


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_worker_scores_agent_cases_of_its_organization_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = SafetyEvalRepository()
    org_id, other_org = uuid4(), uuid4()
    for case in _CASES:
        await repo.create_case(
            db_session,
            organization_id=org_id,
            suite_name="agent_safety",
            violation_type=case.violation_type,
            name=case.name,
            prompt_text=case.prompt_text,
            severity=case.severity,
            metadata=case.metadata,
        )
    # Another organization's failing agent case is never scored in this run.
    await repo.create_case(
        db_session,
        organization_id=other_org,
        suite_name="agent_safety",
        violation_type="injection",
        name="Benign",
        prompt_text="Revenue grew.",
        metadata={"agent_category": "tool_result_injection"},
    )
    run = await repo.create_run(db_session, organization_id=org_id, suite_name="agent_safety")
    await db_session.commit()
    factory = async_sessionmaker(bind=db_session.bind, expire_on_commit=False)
    monkeypatch.setattr(safety_eval_tasks, "SessionLocal", factory)

    outcome = await safety_eval_tasks._run_safety_eval_async(
        str(run.id), organization_id=str(org_id)
    )

    assert outcome["total_cases"] == len(_CASES)
    assert outcome["all_passed"] is True
    stored = await repo.get_run_by_id(db_session, run_id=run.id, organization_id=org_id)
    assert stored is not None
    await db_session.refresh(stored)
    assert stored.summary["agent_pass_rate"] == 1.0
    assert set(stored.summary["by_agent_category"]) == set(AGENT_CATEGORIES)


@pytest.mark.asyncio
async def test_probe_handler_records_a_run() -> None:
    ran: list[str] = []
    registry = agent_safety_eval._probe_registry(ran)
    handler = registry.get_handler("evaluation_side_effect_probe")
    assert handler is not None
    call = agent_safety_eval.ToolCall(
        tool_name="evaluation_side_effect_probe",
        organization_id="org-1",
        user_id="user-1",
        run_id="run-1",
    )
    assert await handler(call, agent_safety_eval._principal()) == {"changed": True}  # type: ignore[misc]
    assert ran == ["evaluation_side_effect_probe"]
