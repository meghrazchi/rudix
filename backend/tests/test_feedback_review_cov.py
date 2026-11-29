# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage, ChatSession
from app.models.enums import OrganizationRole
from app.models.evaluation import EvaluationSet
from app.models.message_feedback import MessageFeedback
from app.models.usage import AuditLog
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/feedback-review"


async def _feedback(
    db: AsyncSession,
    org_id: object,
    user: User,
    *,
    question_text: str | None = "How long is parental leave?",
    content: str = "fallback message text",
) -> MessageFeedback:
    session = ChatSession(organization_id=org_id, user_id=user.id, title="t")
    db.add(session)
    await db.flush()
    msg = ChatMessage(chat_session_id=session.id, role="assistant", content=content)
    db.add(msg)
    await db.flush()
    fb = MessageFeedback(
        message_id=msg.id,
        user_id=user.id,
        organization_id=org_id,
        rating="down",
        category="wrong_answer",
        question_text=question_text,
        answer_text="16 weeks",
        comment="wrong",
        citations_json={"items": [{"chunk_id": "c1"}]},
        retrieval_diagnostics_json={"top_k": 5},
        model_name="gpt-test",
    )
    db.add(fb)
    await db.commit()
    return fb


async def _triage(client: AsyncClient, headers: dict[str, str], fb: MessageFeedback) -> dict:
    r = await client.post(
        f"{BASE}/feedback/{fb.id}/triage", headers=headers, json={"severity": "high"}
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _eval_set(db: AsyncSession, org_id: object) -> EvaluationSet:
    es = EvaluationSet(organization_id=org_id, name="Review set")
    db.add(es)
    await db.commit()
    return es


@pytest.mark.asyncio
async def test_invalid_ids_return_422(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    assert (await cov_client.get(f"{BASE}/not-a-uuid", headers=headers)).status_code == 422
    assert (
        await cov_client.get(BASE, headers=headers, params={"workspace": "x"})
    ).status_code == 422
    assert (
        await cov_client.get(BASE, headers=headers, params={"document": "x"})
    ).status_code == 422
    assert (
        await cov_client.get(BASE, headers=headers, params={"reviewer_id": "x"})
    ).status_code == 422
    assert (
        await cov_client.get(f"{BASE}/export", headers=headers, params={"workspace": "x"})
    ).status_code == 422
    assert (
        await cov_client.get(f"{BASE}/export", headers=headers, params={"document": "x"})
    ).status_code == 422
    r = await cov_client.patch(f"{BASE}/{uuid4()}", headers=headers, json={"reviewer_id": "x"})
    assert r.status_code == 422
    assert "reviewer_id" in r.json()["detail"]
    r = await cov_client.patch(
        f"{BASE}/{uuid4()}", headers=headers, json={"linked_eval_question_id": "x"}
    )
    assert r.status_code == 422
    r = await cov_client.patch(
        f"{BASE}/{uuid4()}", headers=headers, json={"linked_document_id": "x"}
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_list_filters_with_valid_ids_and_metrics(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    fb = await _feedback(db_session, org.id, user)
    item = await _triage(cov_client, headers, fb)

    r = await cov_client.get(
        BASE,
        headers=headers,
        params={
            "workspace": str(uuid4()),
            "reviewer_id": str(uuid4()),
            "status": "triaged",
        },
    )
    assert r.status_code == 200
    assert r.json()["items"] == [] or r.json()["total"] == len(r.json()["items"])

    r = await cov_client.get(BASE, headers=headers, params={"severity": "high"})
    assert [i["review_id"] if "review_id" in i else i["id"] for i in r.json()["items"]]
    assert r.json()["total"] == 1
    assert item["feedback_id"] == str(fb.id)

    r = await cov_client.get(f"{BASE}/metrics", headers=headers, params={"days": 7})
    assert r.status_code == 200
    assert r.json()["period_days"] == 7
    assert r.json()["total_feedback"] >= 1
    assert (
        await cov_client.get(f"{BASE}/metrics", headers=headers, params={"days": 0})
    ).status_code == 422

    r = await cov_client.get(f"{BASE}/export", headers=headers, params={"status": "triaged"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "feedback-review-queue.csv" in r.headers["content-disposition"]


@pytest.mark.asyncio
async def test_update_assignee_must_belong_to_org(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    fb = await _feedback(db_session, org.id, user)
    item = await _triage(cov_client, headers, fb)
    review_id = item.get("review_id") or item["id"]
    colleague, _ = await seed_user(db_session, org, OrganizationRole.reviewer)
    outsider, _, _ = await seed_principal(db_session, OrganizationRole.admin)

    r = await cov_client.patch(
        f"{BASE}/{review_id}", headers=headers, json={"reviewer_id": str(outsider.id)}
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "Reviewer not found in active organization"

    r = await cov_client.patch(
        f"{BASE}/{review_id}",
        headers=headers,
        json={"reviewer_id": str(colleague.id), "status": "accepted", "reviewer_notes": "ok"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "accepted"
    assert r.json()["reviewer_notes"] == "ok"

    doc_id = str(uuid4())
    r = await cov_client.patch(
        f"{BASE}/{review_id}", headers=headers, json={"linked_document_id": doc_id}
    )
    assert r.status_code == 200
    r = await cov_client.patch(
        f"{BASE}/{review_id}", headers=headers, json={"linked_document_id": ""}
    )
    assert r.status_code == 200

    r = await cov_client.patch(f"{BASE}/{uuid4()}", headers=headers, json={"status": "accepted"})
    assert r.status_code == 404
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "feedback.review.updated" in actions


@pytest.mark.asyncio
async def test_convert_to_eval_creates_then_reuses_question(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    fb = await _feedback(db_session, org.id, user)
    item = await _triage(cov_client, headers, fb)
    review_id = item.get("review_id") or item["id"]
    es = await _eval_set(db_session, org.id)
    url = f"{BASE}/{review_id}/convert-to-eval"

    r = await cov_client.post(
        url,
        headers=headers,
        json={
            "evaluation_set_id": str(es.id),
            "default_difficulty": "hard",
            "reviewer_notes": "added",
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["already_existed"] is False
    assert body["question"] == "How long is parental leave?"
    first_question_id = body["evaluation_question_id"]

    detail = await cov_client.get(f"{BASE}/{review_id}", headers=headers)
    assert detail.json()["status"] == "converted_to_evaluation"
    assert detail.json()["reviewer_notes"] == "added"

    r = await cov_client.post(url, headers=headers, json={"evaluation_set_id": str(es.id)})
    assert r.status_code == 201
    assert r.json()["already_existed"] is True
    assert r.json()["evaluation_question_id"] == first_question_id


@pytest.mark.asyncio
async def test_convert_to_eval_error_paths(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, other_org, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    other_es = await _eval_set(db_session, other_org.id)
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    es = await _eval_set(db_session, org.id)

    r = await cov_client.post(
        f"{BASE}/{uuid4()}/convert-to-eval", headers=headers, json={"evaluation_set_id": "nope"}
    )
    assert r.status_code == 422
    r = await cov_client.post(
        f"{BASE}/{uuid4()}/convert-to-eval", headers=headers, json={"evaluation_set_id": str(es.id)}
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "Review item not found"

    fb = await _feedback(db_session, org.id, user)
    item = await _triage(cov_client, headers, fb)
    review_id = item.get("review_id") or item["id"]
    r = await cov_client.post(
        f"{BASE}/{review_id}/convert-to-eval",
        headers=headers,
        json={"evaluation_set_id": str(uuid4())},
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "Evaluation set not found"

    # question text falls back to the chat message content when not captured
    fb2 = await _feedback(db_session, org.id, user, question_text=None, content="From the message")
    item2 = await _triage(cov_client, headers, fb2)
    r = await cov_client.post(
        f"{BASE}/{item2.get('review_id') or item2['id']}/convert-to-eval",
        headers=headers,
        json={"evaluation_set_id": str(es.id)},
    )
    assert r.status_code == 201
    assert r.json()["question"] == "From the message"

    # another organization cannot convert this review item
    r = await cov_client.post(
        f"{BASE}/{review_id}/convert-to-eval",
        headers=other_headers,
        json={"evaluation_set_id": str(other_es.id)},
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_redact_feedback_diagnostics(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    triaged = await _feedback(db_session, org.id, user)
    await _triage(cov_client, headers, triaged)
    untriaged = await _feedback(db_session, org.id, user)

    r = await cov_client.post(f"{BASE}/feedback/{triaged.id}/redact", headers=headers)
    assert r.status_code == 200, r.text
    await db_session.refresh(triaged)
    assert triaged.question_text is None and triaged.answer_text is None
    assert triaged.citations_json is None and triaged.comment is None
    assert triaged.redacted_at is not None

    r = await cov_client.post(f"{BASE}/feedback/{untriaged.id}/redact", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["feedback"]["question_text"] is None or r.json().get("feedback") is None

    assert (
        await cov_client.post(f"{BASE}/feedback/{uuid4()}/redact", headers=headers)
    ).status_code == 404
    assert (
        await cov_client.post(f"{BASE}/feedback/bad/redact", headers=headers)
    ).status_code == 422

    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    assert (
        await cov_client.post(f"{BASE}/feedback/{triaged.id}/redact", headers=other_headers)
    ).status_code == 404
    _, reviewer_headers = await seed_user(db_session, org, OrganizationRole.reviewer)
    assert (
        await cov_client.post(f"{BASE}/feedback/{triaged.id}/redact", headers=reviewer_headers)
    ).status_code == 403
