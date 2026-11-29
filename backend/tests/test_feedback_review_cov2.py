# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import OrganizationRole
from app.models.evaluation import EvaluationQuestion
from tests.test_feedback_review_cov import BASE, _eval_set, _feedback, _triage

pytest_plugins = ["tests.cov_http3_support"]


@pytest.mark.asyncio
async def test_convert_to_eval_fails_safely_when_feedback_or_text_is_missing(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    es = await _eval_set(db_session, org.id)

    textless = await _feedback(db_session, org.id, user, question_text=None, content="")
    item = await _triage(cov_client, headers, textless)
    resp = await cov_client.post(
        f"{BASE}/{item.get('review_id') or item['id']}/convert-to-eval",
        headers=headers,
        json={"evaluation_set_id": str(es.id)},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "No question text available for this feedback item"

    orphan = await _feedback(db_session, org.id, user)
    orphan_item = await _triage(cov_client, headers, orphan)
    await db_session.delete(orphan)
    await db_session.commit()
    gone = await cov_client.post(
        f"{BASE}/{orphan_item.get('review_id') or orphan_item['id']}/convert-to-eval",
        headers=headers,
        json={"evaluation_set_id": str(es.id)},
    )
    assert gone.status_code == 404
    assert gone.json()["detail"] == "Feedback not found"


@pytest.mark.asyncio
async def test_converted_question_keeps_trace_and_selected_citations(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    es = await _eval_set(db_session, org.id)
    fb = await _feedback(db_session, org.id, user)
    fb.trace_id = "trace-123"
    fb.selected_citation_ids = ["c1", "c2"]
    await db_session.commit()
    item = await _triage(cov_client, headers, fb)

    resp = await cov_client.post(
        f"{BASE}/{item.get('review_id') or item['id']}/convert-to-eval",
        headers=headers,
        json={"evaluation_set_id": str(es.id)},
    )
    assert resp.status_code == 201, resp.text
    question = (
        await db_session.execute(
            select(EvaluationQuestion).where(EvaluationQuestion.evaluation_set_id == es.id)
        )
    ).scalar_one()
    assert question.metadata_json["trace_id"] == "trace-123"
    assert question.metadata_json["selected_citation_ids"] == ["c1", "c2"]
    assert question.metadata_json["category"] == "wrong_answer"
