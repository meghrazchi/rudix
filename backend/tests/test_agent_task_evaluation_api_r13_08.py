"""HTTP-level validation of the ``agent_task`` dataset type (1.3.0, R13-08): an unknown
``scope.dataset_type`` and an invalid ``metadata.agent_task`` are 422s on the real routes,
and nothing is stored."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluation_sets_api import (  # noqa: F401 - the client fixture
    _auth_headers,
    _seed_principal,
    evaluation_sets_client,
)

from app.auth.token_codec import create_app_access_token
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.models.enums import OrganizationRole
from app.models.evaluation import EvaluationQuestion, EvaluationSet

pytestmark = pytest.mark.asyncio

_repo = EvaluationRepository()


async def _setup(db_session: AsyncSession) -> tuple[dict[str, str], EvaluationSet]:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    evaluation_set = await _repo.create_evaluation_set(
        db_session, organization_id=organization.id, name="Agent tasks"
    )
    await db_session.commit()
    token = create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    return _auth_headers(token=token, organization_id=str(organization.id)), evaluation_set


async def test_patch_scope_rejects_an_unknown_dataset_type(
    evaluation_sets_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    headers, evaluation_set = await _setup(db_session)

    response = await evaluation_sets_client.patch(
        f"/api/v1/evaluation-sets/{evaluation_set.id}",
        headers=headers,
        json={"scope": {"dataset_type": "chatbot"}},
    )

    assert response.status_code == 422
    assert "scope.dataset_type must be 'rag' or 'agent_task'" in str(response.json())
    await db_session.refresh(evaluation_set)
    assert (evaluation_set.scope_json or {}).get("dataset_type") is None

    accepted = await evaluation_sets_client.patch(
        f"/api/v1/evaluation-sets/{evaluation_set.id}",
        headers=headers,
        json={"scope": {"dataset_type": "agent_task"}},
    )
    assert accepted.status_code == 200
    assert accepted.json()["scope"]["dataset_type"] == "agent_task"


async def test_question_create_rejects_an_invalid_agent_task(
    evaluation_sets_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    headers, evaluation_set = await _setup(db_session)

    response = await evaluation_sets_client.post(
        f"/api/v1/evaluation-sets/{evaluation_set.id}/questions",
        headers=headers,
        json={"question": "Find the policy", "metadata": {"agent_task": {"max_steps": 0}}},
    )

    assert response.status_code == 422
    assert "metadata.agent_task is invalid at max_steps" in str(response.json())
    stored = await db_session.scalars(
        select(EvaluationQuestion).where(EvaluationQuestion.evaluation_set_id == evaluation_set.id)
    )
    assert list(stored.all()) == []


async def test_question_update_rejects_an_invalid_agent_task(
    evaluation_sets_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    headers, evaluation_set = await _setup(db_session)
    question = await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evaluation_set.id,
        question="Find the policy",
        metadata={"agent_task": {"max_steps": 3}},
    )
    await db_session.commit()

    response = await evaluation_sets_client.patch(
        f"/api/v1/evaluation-sets/{evaluation_set.id}/questions/{question.id}",
        headers=headers,
        json={"metadata": {"agent_task": {"unknown_field": True}}},
    )

    assert response.status_code == 422
    assert "metadata.agent_task is invalid at unknown_field" in str(response.json())
    await db_session.refresh(question)
    assert question.metadata_json["agent_task"]["max_steps"] == 3
