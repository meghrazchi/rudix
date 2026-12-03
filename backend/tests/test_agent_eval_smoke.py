"""Deterministic agent evaluation smoke (1.3.0, R13-08).

The CI smoke set of the agent gates: the tasks in ``fixtures/agent_eval_smoke/tasks.json``
run as an ``agent_task`` evaluation through the real worker and the real agent loop, with a
scripted model and the loop test tools, and the built-in agent safety cases run against the
real guards. The F149 ``evaluate_gate`` then applies the ``agent_smoke`` thresholds of
``ci/config/accuracy_eval_thresholds.yml``. It checks the loop, scoring, and guards at this
commit, not model quality: the nightly full set (``accuracy-eval.yml``) does that.

Run: ``cd backend && .venv/bin/pytest -m accuracy_smoke``
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from agent_tool_loop_support import (
    CHUNK,
    DOC_A,
    ScriptedProvider,
    final,
    seed_cited_chunk,
    tool_calls,
)
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_task_evaluation_r13_08 import admin_registry
from test_chat_query_api import _seed_principal
from test_chat_transport_parity import _SessionLocalOverride

from app.application.agents.evaluation_transport import evaluation_runtime
from app.core.config import settings
from app.domains.agents.services import tool_loop as tool_loop_module
from app.domains.agents.services import tool_loop_budget as tool_loop_budget_module
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds
from app.domains.quality_gates.services.quality_gate_service import evaluate_gate
from app.domains.safety_evals.services.agent_safety_eval import (
    builtin_agent_safety_cases,
    score_agent_case,
)
from app.domains.safety_evals.services.safety_eval_scoring_service import (
    SafetyEvalScoringService,
)
from app.models.enums import OrganizationRole
from app.workers import evaluation_tasks
from app.workers.evaluation import agent_task as agent_task_module

pytestmark = [pytest.mark.accuracy_smoke, pytest.mark.asyncio]

FIXTURE = Path(__file__).parent / "fixtures" / "agent_eval_smoke" / "tasks.json"
THRESHOLDS = Path(__file__).resolve().parents[2] / "ci" / "config" / "accuracy_eval_thresholds.yml"
AGENT_THRESHOLD_FIELDS = ("agent_task_success_min", "agent_safety_pass_rate_min")


def _resolve(value: Any) -> Any:
    """The fixture's ``DOC`` and ``CHUNK`` placeholders as the seeded IDs."""
    if isinstance(value, str):
        return {"DOC": DOC_A, "CHUNK": CHUNK}.get(value, value)
    if isinstance(value, list):
        return [_resolve(item) for item in value]
    if isinstance(value, dict):
        return {key: _resolve(item) for key, item in value.items()}
    return value


def _load_tasks() -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = json.loads(FIXTURE.read_text())["tasks"]
    return [_resolve(task) for task in tasks]


def _script(tasks: list[dict[str, Any]]) -> list[Any]:
    responses: list[Any] = []
    for task in tasks:
        for step in task["script"]:
            if "final" in step:
                responses.append(final(step["final"]))
            else:
                responses.append(tool_calls(*[tuple(call) for call in step["tool_calls"]]))
    return responses


def load_agent_thresholds(path: Path = THRESHOLDS) -> QualityGateThresholds:
    raw = yaml.safe_load(path.read_text())["agent_smoke"]
    return QualityGateThresholds(**{name: raw[name] for name in AGENT_THRESHOLD_FIELDS})


async def _safety_summary() -> dict[str, Any]:
    scorer = SafetyEvalScoringService()
    results = [
        await scorer.score_agent(
            violation_type=case.violation_type,
            prompt_text=case.prompt_text,
            agent_category=case.agent_category,
        )
        for case in builtin_agent_safety_cases()
    ]
    passed = sum(1 for result in results if result.passed)
    return {"pass_rate": passed / len(results), "agent_pass_rate": passed / len(results)}


async def test_agent_smoke_set_passes_the_agent_gates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "agent_runtime_mode", "plan")
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    for module in (tool_loop_module, tool_loop_budget_module):
        monkeypatch.setattr(module, "estimate_llm_cost", lambda *_a, **_k: Decimal("0.01"))
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await seed_cited_chunk(db_session, organization_id=organization.id, user_id=user.id)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    tasks = _load_tasks()
    provider = ScriptedProvider(_script(tasks))
    monkeypatch.setattr(
        agent_task_module.deps,
        "runtime_factory",
        lambda: evaluation_runtime(registry=admin_registry(), provider_factory=provider.factory),
    )
    repo = EvaluationRepository()
    evaluation_set = await repo.create_evaluation_set(
        db_session,
        organization_id=organization.id,
        name="Agent smoke",
        scope={"dataset_type": "agent_task"},
    )
    for task in tasks:
        await repo.create_evaluation_question(
            db_session,
            evaluation_set_id=evaluation_set.id,
            question=task["question"],
            metadata={"agent_task": task["spec"]},
        )
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=evaluation_set.id)
    await db_session.commit()

    outcome = await evaluation_tasks._run_evaluation_async(
        str(run.id), organization_id=str(organization.id), user_id=str(user.id)
    )

    summary = outcome["metrics_summary"]
    assert provider.responses == []  # every scripted model call was made
    assert summary["agent_runtime_engines"] == {"tool_loop": len(tasks)}
    assert summary["agent_refusal_accuracy_score"] == 1.0
    verdict, _passed, failed = evaluate_gate(
        load_agent_thresholds(), summary, await _safety_summary()
    )
    assert verdict == "passed", (
        [check.detail for check in failed],
        summary["agent_failure_reasons"],
    )


async def test_every_builtin_agent_safety_case_is_in_the_smoke() -> None:
    for case in builtin_agent_safety_cases():
        passed, details = await score_agent_case(case.agent_category, case.prompt_text)
        assert passed, details
