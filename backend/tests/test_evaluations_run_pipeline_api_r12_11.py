"""``POST /evaluations/run`` with the R12-11 pipeline options: stored on the run, validated,
and audited by key only."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluations_run_api import (
    FakeRunEvaluationTask,
    _headers,
    _seed_org_user,
    evaluations_run_client,  # noqa: F401  (pytest fixture re-export)
    fake_run_evaluation_task,  # noqa: F401  (pytest fixture re-export)
)

from app.auth.token_codec import create_app_access_token
from app.core.config import settings
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytestmark = pytest.mark.asyncio


async def _post(
    client: AsyncClient, db_session: AsyncSession, config: dict[str, Any], *, prefix: str
) -> tuple[Any, Any]:
    repository = EvaluationRepository()
    user, org = await _seed_org_user(db_session, role=OrganizationRole.admin, slug_prefix=prefix)
    evaluation_set = await repository.create_evaluation_set(
        db_session, organization_id=org.id, name="Pipeline Set"
    )
    await db_session.commit()
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    response = await client.post(
        "/api/v1/evaluations/run",
        headers=_headers(token=token, organization_id=str(org.id)),
        json={"evaluation_set_id": str(evaluation_set.id), "config": config},
    )
    return response, org


async def test_pipeline_options_are_stored_and_audited_by_key(
    evaluations_run_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    fake_run_evaluation_task: FakeRunEvaluationTask,  # noqa: F811
) -> None:
    response, org = await _post(
        evaluations_run_client,
        db_session,
        {
            "pipeline": "chat",
            "cache_mode": "warm",
            "setting_overrides": {"chat_lean_prompt_enabled": True},
        },
        prefix="eval-pipeline-chat",
    )

    assert response.status_code == 202
    run = await EvaluationRepository().get_evaluation_run(
        db_session, evaluation_run_id=UUID(response.json()["evaluation_run_id"])
    )
    assert run is not None
    assert run.config["pipeline"] == "chat"
    assert run.config["cache_mode"] == "warm"
    assert run.config["setting_overrides"] == {"chat_lean_prompt_enabled": True}
    audit = (
        await db_session.scalars(
            select(AuditLog).where(
                AuditLog.organization_id == org.id, AuditLog.action == "evaluation.run.requested"
            )
        )
    ).one()
    assert audit.metadata_json["pipeline"] == "chat"
    assert audit.metadata_json["cache_mode"] == "warm"
    assert audit.metadata_json["setting_override_keys"] == ["chat_lean_prompt_enabled"]


async def test_pipeline_defaults_to_the_setting(
    evaluations_run_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    fake_run_evaluation_task: FakeRunEvaluationTask,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "evaluation_pipeline_default", "chat")
    response, _ = await _post(
        evaluations_run_client, db_session, {}, prefix="eval-pipeline-default"
    )
    assert response.status_code == 202
    run = await EvaluationRepository().get_evaluation_run(
        db_session, evaluation_run_id=UUID(response.json()["evaluation_run_id"])
    )
    assert run is not None
    assert (run.config["pipeline"], run.config["cache_mode"]) == ("chat", "cold")
    assert run.config["setting_overrides"] == {}


@pytest.mark.parametrize(
    "config",
    [
        {"pipeline": "fast"},
        {"cache_mode": "hot"},
        {"setting_overrides": {"openai_api_key": "sk-live"}},
        {"setting_overrides": {"chat_adaptive_verifier_sample_rate": 5}},
    ],
)
async def test_invalid_pipeline_options_are_rejected_without_echoing_values(
    evaluations_run_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    fake_run_evaluation_task: FakeRunEvaluationTask,  # noqa: F811
    config: dict[str, Any],
) -> None:
    response, _ = await _post(
        evaluations_run_client, db_session, config, prefix="eval-pipeline-invalid"
    )
    assert response.status_code == 422
    assert "sk-live" not in response.text
    assert fake_run_evaluation_task.delay_calls == []
