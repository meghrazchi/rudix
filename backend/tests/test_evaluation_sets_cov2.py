# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http import evaluation_sets
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.feedback_review_item import FeedbackReviewItem
from app.models.message_feedback import MessageFeedback

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/evaluation-sets"


async def _make_set(client: AsyncClient, headers: dict[str, str]) -> str:
    r = await client.post(BASE, headers=headers, json={"name": "Set"})
    assert r.status_code == 201
    return str(r.json()["evaluation_set_id"])


def test_question_payload_normalisation_ignores_malformed_tags() -> None:
    def question(metadata: dict | None) -> object:
        return SimpleNamespace(metadata_json=metadata)

    normalise = evaluation_sets._normalize_question_payload
    assert normalise(question(None)) == ([], {})  # type: ignore[arg-type]
    assert normalise(question({"tags": "not-a-list", "k": 1})) == ([], {"k": 1})  # type: ignore[arg-type]
    tags, rest = normalise(question({"tags": [" a ", 3, "", "b"], "k": 1}))  # type: ignore[arg-type]
    assert (tags, rest) == (["a", "b"], {"k": 1})


@pytest.mark.asyncio
async def test_duplicate_returns_404_when_copy_cannot_be_created(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    set_id = await _make_set(cov_client, headers)

    async def _nothing(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(evaluation_sets.evaluation_repository, "duplicate_evaluation_set", _nothing)
    resp = await cov_client.post(f"{BASE}/{set_id}/duplicate", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Evaluation set not found"


@pytest.mark.asyncio
async def test_feedback_conversion_advances_open_review_items_only(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    set_id = await _make_set(cov_client, headers)
    chat = ChatSession(organization_id=org.id, user_id=user.id, title="t")
    db_session.add(chat)
    await db_session.flush()
    feedback: list[MessageFeedback] = []
    for text in ("open question", "fixed question"):
        msg = ChatMessage(chat_session_id=chat.id, role="user", content=text)
        db_session.add(msg)
        await db_session.flush()
        fb = MessageFeedback(
            message_id=msg.id,
            user_id=user.id,
            organization_id=org.id,
            rating="down",
            category="incorrect",
            question_text=text,
        )
        db_session.add(fb)
        await db_session.flush()
        feedback.append(fb)
    open_item = FeedbackReviewItem(feedback_id=feedback[0].id, organization_id=org.id, status="new")
    fixed_item = FeedbackReviewItem(
        feedback_id=feedback[1].id, organization_id=org.id, status="fixed"
    )
    db_session.add_all([open_item, fixed_item])
    await db_session.commit()

    resp = await cov_client.post(
        f"{BASE}/from-feedback",
        headers=headers,
        json={"evaluation_set_id": set_id, "feedback_ids": [str(f.id) for f in feedback]},
    )
    assert resp.status_code == 201
    assert resp.json()["created"] == 2

    rows = {
        row.feedback_id: row
        for row in (await db_session.execute(select(FeedbackReviewItem))).scalars().all()
    }
    advanced = rows[feedback[0].id]
    await db_session.refresh(advanced)
    assert advanced.status == "eval_created"
    assert advanced.linked_eval_question_id is not None
    assert advanced.resolved_at is not None
    untouched = rows[feedback[1].id]
    await db_session.refresh(untouched)
    assert untouched.status == "fixed"
    assert untouched.linked_eval_question_id is None


@pytest.mark.asyncio
async def test_question_update_links_and_clears_expected_document(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    doc = await DocumentRepository().create_document(
        db_session,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="expected.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.indexed.value,
    )
    await db_session.commit()
    set_id = await _make_set(cov_client, headers)
    created = await cov_client.post(
        f"{BASE}/{set_id}/questions", headers=headers, json={"question": "What is expected?"}
    )
    url = f"{BASE}/{set_id}/questions/{created.json()['evaluation_question_id']}"

    linked = await cov_client.patch(
        url, headers=headers, json={"expected_document_id": str(doc.id)}
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["expected_document_id"] == str(doc.id)
    cleared = await cov_client.patch(url, headers=headers, json={"expected_document_id": ""})
    assert cleared.status_code == 200
    assert cleared.json()["expected_document_id"] is None
