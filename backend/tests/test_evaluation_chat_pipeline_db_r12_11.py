"""Evaluation through the chat pipeline against the database (1.2.0, R12-11): the run's
principal and one question end to end through the evaluation transport."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    _inject_providers,
    _seed_principal,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)
from test_chat_transport_parity import ANSWER, QUESTION, _seed_two_documents, _SessionLocalOverride

from app.models.chat import ChatMessage, ChatSession
from app.models.enums import OrganizationRole
from app.models.usage import UsageEvent
from app.workers import evaluation_tasks
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation.config import _parse_run_config
from app.workers.evaluation.principal import EVALUATION_AUTH_PROVIDER, resolve_evaluation_principal

pytestmark = [pytest.mark.isolation, pytest.mark.asyncio]


async def test_principal_is_the_admin_who_started_the_run(db_session: AsyncSession) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    resolved = await resolve_evaluation_principal(
        db_session,
        organization_id=organization.id,
        user_id=str(user.id),
        evaluation_run_id=uuid4(),
    )
    assert resolved.usage_user_id == user.id
    assert resolved.principal.user_id == str(user.id)
    assert resolved.principal.organization_id == str(organization.id)
    assert resolved.principal.roles == ["admin"]
    assert resolved.principal.auth_provider == EVALUATION_AUTH_PROVIDER


@pytest.mark.parametrize("user_id", [None, "not-a-uuid"])
async def test_principal_without_a_user_is_a_synthetic_admin(user_id: str | None) -> None:
    run_id = uuid4()
    org_id = uuid4()
    resolved = await resolve_evaluation_principal(
        object(),  # type: ignore[arg-type]  # no query for a synthetic principal
        organization_id=org_id,
        user_id=user_id,
        evaluation_run_id=run_id,
    )
    assert resolved.usage_user_id is None
    assert resolved.principal.user_id == str(run_id)
    assert resolved.principal.organization_id == str(org_id)
    assert resolved.principal.roles == ["admin"]


async def test_principal_refuses_a_member_another_org_and_an_inactive_user(
    db_session: AsyncSession,
) -> None:
    member, organization, other_org = await _seed_principal(
        db_session, role=OrganizationRole.member
    )
    admin, admin_org, _ = await _seed_principal(db_session, role=OrganizationRole.admin)

    with pytest.raises(PermanentTaskError, match="no longer allowed"):
        await resolve_evaluation_principal(
            db_session,
            organization_id=organization.id,
            user_id=str(member.id),
            evaluation_run_id=uuid4(),
        )
    # Cross-organisation: an admin of another organisation is not a member here.
    with pytest.raises(PermanentTaskError, match="no longer allowed"):
        await resolve_evaluation_principal(
            db_session,
            organization_id=other_org.id,
            user_id=str(admin.id),
            evaluation_run_id=uuid4(),
        )
    admin.is_active = False
    await db_session.commit()
    with pytest.raises(PermanentTaskError, match="no longer allowed"):
        await resolve_evaluation_principal(
            db_session,
            organization_id=admin_org.id,
            user_id=str(admin.id),
            evaluation_run_id=uuid4(),
        )


async def test_question_end_to_end_through_the_chat_pipeline(
    chat_query_client: Any,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.admin)
    await _seed_two_documents(db_session, organization=organization, user=user)
    _inject_providers(monkeypatch, answer=ANSWER)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", _SessionLocalOverride(db_session))
    run_id = uuid4()
    # A service-account run: the synthetic principal has no users row.
    resolved = await resolve_evaluation_principal(
        db_session, organization_id=organization.id, user_id=None, evaluation_run_id=run_id
    )

    computed = await evaluation_tasks._evaluate_question_chat_pipeline_async(
        question_text=QUESTION,
        expected_answer="Employees receive twenty days of annual leave.",
        expected_document_id=None,
        expected_page_number=None,
        principal=resolved.principal,
        evaluation_run_id=run_id,
        usage_user_id=resolved.usage_user_id,
        config=_parse_run_config({"top_k": 3, "rerank": False, "pipeline": "chat"}),
        request_id="eval-e2e",
    )

    details = computed.details
    assert details["pipeline"] == "chat"
    assert details["not_found"] is False
    assert details["token_input_count"] > 0
    assert details["llm_call_count"] >= 1
    assert details["cache_hits"] == {"answer": False, "retrieval": False, "rewrite": False}
    assert "generate" in details["stage_costs"]
    assert computed.metrics.llm_call_count == details["llm_call_count"]
    assert await db_session.scalar(select(func.count()).select_from(ChatMessage)) == 0
    assert await db_session.scalar(select(func.count()).select_from(ChatSession)) == 0
    event = (await db_session.scalars(select(UsageEvent))).one()
    assert event.event_type == "evaluation.chat_completion"
    assert event.user_id is None
    assert event.organization_id == organization.id
