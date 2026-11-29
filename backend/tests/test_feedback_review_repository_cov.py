from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.feedback_review.repositories.review import FeedbackReviewRepository
from app.models.chat import ChatMessage, ChatSession
from app.models.feedback_review_item import FeedbackReviewItem
from app.models.message_feedback import MessageFeedback
from app.models.organization import Organization
from app.models.user import User

repo = FeedbackReviewRepository()


async def seed(
    db: AsyncSession,
    *,
    org: Organization | None = None,
    user: User | None = None,
    confidence: float = 0.5,
    category: str = "wrong_answer",
    rating: str = "down",
    reason: str | None = None,
    model: str = "gpt-a",
    citations: list[str] | None = None,
) -> tuple[Organization, User, MessageFeedback]:
    if org is None:
        org = Organization(name="FR", slug=f"fr-{uuid4().hex}")
        db.add(org)
        await db.flush()
    if user is None:
        user = User(
            organization_id=org.id,
            external_auth_id=f"u-{uuid4().hex}",
            email=f"{uuid4().hex}@example.com",
        )
        db.add(user)
        await db.flush()
    session = ChatSession(organization_id=org.id, user_id=user.id, title="t")
    db.add(session)
    await db.flush()
    msg = ChatMessage(
        chat_session_id=session.id, role="assistant", content="c", confidence_score=confidence
    )
    db.add(msg)
    await db.flush()
    fb = MessageFeedback(
        message_id=msg.id,
        user_id=user.id,
        organization_id=org.id,
        rating=rating,
        category=category,
        reason=reason,
        model_name=model,
        selected_citation_ids=citations,
    )
    db.add(fb)
    await db.flush()
    return org, user, fb


async def triage(
    db: AsyncSession, org: Organization, user: User, fb: MessageFeedback, severity: str = "medium"
) -> FeedbackReviewItem:
    item, created = await repo.get_or_create_review_item(
        db,
        feedback_id=fb.id,
        organization_id=org.id,
        reviewer_id=user.id,
        severity=severity,
        reviewer_notes=None,
    )
    assert created is True
    return item


async def ids(db: AsyncSession, org: Organization, **filters: object) -> tuple[set[UUID], int]:
    items, total = await repo.list_review_items(db, organization_id=org.id, **filters)  # type: ignore[arg-type]
    return {i.feedback_id for i in items}, total


@pytest.mark.asyncio
async def test_get_by_feedback_is_org_scoped_and_create_is_idempotent(
    db_session: AsyncSession,
) -> None:
    org, user, fb = await seed(db_session)
    item = await triage(db_session, org, user, fb)
    again, created = await repo.get_or_create_review_item(
        db_session,
        feedback_id=fb.id,
        organization_id=org.id,
        reviewer_id=user.id,
        severity="high",
        reviewer_notes="x",
    )
    assert created is False and again.id == item.id
    found = await repo.get_review_item_by_feedback(
        db_session, feedback_id=fb.id, organization_id=org.id
    )
    assert found is not None and found.id == item.id
    assert (
        await repo.get_review_item_by_feedback(
            db_session, feedback_id=fb.id, organization_id=uuid4()
        )
        is None
    )
    assert (
        await repo.get_review_item(db_session, review_id=item.id, organization_id=uuid4()) is None
    )


@pytest.mark.asyncio
async def test_list_filters(db_session: AsyncSession) -> None:
    doc_id = uuid4()
    org, user, fb1 = await seed(
        db_session, confidence=0.9, reason="bad", model="gpt-a", citations=[str(doc_id)]
    )
    _, _, fb2 = await seed(
        db_session,
        org=org,
        user=user,
        confidence=0.2,
        category="missing_info",
        rating="up",
        model="gpt-b",
    )
    i1 = await triage(db_session, org, user, fb1, "high")
    await triage(db_session, org, user, fb2, "low")
    other_org, other_user, other_fb = await seed(db_session)
    await triage(db_session, other_org, other_user, other_fb)

    assert await ids(db_session, org) == ({fb1.id, fb2.id}, 2)
    assert await ids(db_session, org, workspace_id=uuid4()) == (set(), 0)
    assert await ids(db_session, org, workspace_id=org.id) == ({fb1.id, fb2.id}, 2)
    assert await ids(db_session, org, severity="high") == ({fb1.id}, 1)
    assert await ids(db_session, org, reviewer_id=user.id) == ({fb1.id, fb2.id}, 2)
    assert await ids(db_session, org, reviewer_id=uuid4()) == (set(), 0)
    assert await ids(db_session, org, category="missing_info") == ({fb2.id}, 1)
    assert await ids(db_session, org, model_name="gpt-a") == ({fb1.id}, 1)
    assert await ids(db_session, org, confidence_min=0.5) == ({fb1.id}, 1)
    assert await ids(db_session, org, confidence_max=0.5) == ({fb2.id}, 1)
    assert await ids(db_session, org, model_name="gpt-b", confidence_max=0.5) == ({fb2.id}, 1)
    assert await ids(db_session, org, rating="up") == ({fb2.id}, 1)
    assert await ids(db_session, org, reason="bad") == ({fb1.id}, 1)
    assert await ids(db_session, org, rating="down", reason="bad") == ({fb1.id}, 1)
    assert await ids(db_session, org, category="wrong_answer", rating="down") == (
        {fb1.id},
        1,
    )
    assert await ids(db_session, org, status="triaged") == ({fb1.id, fb2.id}, 2)
    page, total = await repo.list_review_items(db_session, organization_id=org.id, limit=1)
    assert len(page) == 1 and total == 2
    # Document filter matches the linked document or a cited document.
    i1.linked_document_id = doc_id
    await db_session.flush()
    if db_session.get_bind().dialect.name == "postgresql":
        assert (await ids(db_session, org, document_id=doc_id))[0] == {fb1.id}
        assert (await ids(db_session, org, document_id=uuid4()))[0] == set()
    else:
        # The cited-document match uses the JSONB containment operator (PostgreSQL only).
        with pytest.raises(OperationalError):
            await ids(db_session, org, document_id=doc_id)


@pytest.mark.asyncio
async def test_update_review_item_transitions(db_session: AsyncSession) -> None:
    org, user, fb = await seed(db_session)
    item = await triage(db_session, org, user, fb)
    reviewer = uuid4()
    assert (
        await repo.update_review_item(
            db_session, review_id=uuid4(), organization_id=org.id, reviewer_id=reviewer
        )
        is None
    )

    async def update(**kw: object) -> FeedbackReviewItem:
        out = await repo.update_review_item(
            db_session,
            review_id=item.id,
            organization_id=org.id,
            reviewer_id=user.id,
            **kw,  # type: ignore[arg-type]
        )
        assert out is not None
        return out

    resolved = await update(status="resolved")
    assert resolved.status == "resolved"
    stamp = resolved.resolved_at
    assert stamp is not None
    # A second terminal status keeps the original resolution time.
    assert (await update(status="rejected")).resolved_at == stamp
    reopened = await update(status="triaged")
    assert reopened.resolved_at is None
    converted = await update(status="converted_to_evaluation")
    assert converted.resolved_at is not None

    eval_id, doc_id, assignee = uuid4(), uuid4(), uuid4()
    updated = await update(
        severity="high",
        reviewer_notes="notes",
        assignee_id=assignee,
        linked_eval_question_id=eval_id,
        linked_document_id=doc_id,
    )
    assert (updated.severity, updated.reviewer_notes) == ("high", "notes")
    assert updated.reviewer_id == assignee
    assert updated.linked_eval_question_id == eval_id
    assert updated.linked_document_id == doc_id
    cleared = await update(clear_linked_eval=True, clear_linked_document=True)
    assert cleared.linked_eval_question_id is None and cleared.linked_document_id is None
    # Without an assignee the acting reviewer is recorded.
    assert (await update(reviewer_notes="again")).reviewer_id == user.id
