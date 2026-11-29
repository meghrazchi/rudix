"""Notification and verified-answer repository branches; recovery token race (round 2)."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import account_recovery_service as recovery
from app.domains.auth.services import one_time_tokens
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.domains.verified_answers.repositories.verified_answers import VerifiedAnswerRepository
from app.models.collection import Collection
from app.models.document import Document
from app.models.enums import NotificationEventType, NotificationSeverity
from app.models.organization import Organization
from app.models.user import User


async def seed(db: AsyncSession) -> tuple[Organization, User]:
    org = Organization(name="Repo", slug=f"repo-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"u-{uuid4().hex}", email=f"{uuid4().hex}@e.com"
    )
    db.add(user)
    await db.flush()
    return org, user


@pytest.mark.asyncio
async def test_get_notification_is_scoped_to_organization_and_user(
    db_session: AsyncSession,
) -> None:
    org, user = await seed(db_session)
    other_org, other_user = await seed(db_session)
    repo = NotificationRepository()
    created = await repo.create_notification(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        event_type=NotificationEventType.upload_indexed,
        severity=NotificationSeverity.info,
        title="Indexed",
    )
    found = await repo.get_notification(
        db_session, notification_id=created.id, organization_id=org.id, user_id=user.id
    )
    assert found is not None and found.title == "Indexed"
    for organization_id, user_id in ((other_org.id, user.id), (org.id, other_user.id)):
        assert (
            await repo.get_notification(
                db_session,
                notification_id=created.id,
                organization_id=organization_id,
                user_id=user_id,
            )
            is None
        )


@pytest.mark.asyncio
async def test_verified_answer_content_updates_and_citation_replacement(
    db_session: AsyncSession,
) -> None:
    org, user = await seed(db_session)
    repo = VerifiedAnswerRepository()
    answer = await repo.create(
        db_session,
        organization_id=org.id,
        title="T",
        question="Q?",
        answer_text="A",
        tags=None,
        collection_id=None,
        owner_id=None,
        requires_citations=False,
        review_date=None,
        expiry_date=None,
        source_message_id=None,
        created_by_id=user.id,
    )
    collection = Collection(organization_id=org.id, name="Policies")
    db_session.add(collection)
    await db_session.flush()
    review, expiry = date(2027, 1, 1), date(2028, 1, 1)
    await repo.update_content(
        db_session,
        answer,
        title="T2",
        question="Q2?",
        answer_text="A2",
        tags="a,b",
        collection_id=collection.id,
        requires_citations=True,
        review_date=review,
        expiry_date=expiry,
        change_reason="edit",
        changed_by_id=user.id,
    )
    assert (answer.title, answer.question, answer.answer_text) == ("T2", "Q2?", "A2")
    assert answer.tags == "a,b" and answer.requires_citations is True
    assert answer.collection_id == collection.id
    assert (answer.review_date, answer.expiry_date) == (review, expiry)
    # A no-op update keeps every field.
    await repo.update_content(
        db_session,
        answer,
        title=None,
        question=None,
        answer_text=None,
        tags=None,
        collection_id=None,
        requires_citations=None,
        review_date=None,
        expiry_date=None,
        change_reason="noop",
        changed_by_id=user.id,
    )
    assert answer.title == "T2" and answer.expiry_date == expiry

    document = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="d.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key=f"k/{uuid4()}",
        status="indexed",
        checksum=uuid4().hex * 2,
    )
    db_session.add(document)
    await db_session.flush()
    await repo.replace_citations(
        db_session,
        answer,
        [{"document_id": str(document.id), "text_snippet": "first", "citation_order": 1}],
    )
    await repo.replace_citations(
        db_session,
        answer,
        [
            {"document_id": str(document.id), "text_snippet": "second", "page_number": 3},
        ],
    )
    loaded = await repo.get(db_session, answer_id=answer.id, organization_id=org.id)
    assert loaded is not None
    await db_session.refresh(loaded, ["citations"])
    assert [(c.text_snippet, c.page_number) for c in loaded.citations] == [("second", 3)]


@pytest.mark.asyncio
async def test_recovery_link_used_twice_is_rejected(db_session: AsyncSession) -> None:
    _, user = await seed(db_session)
    purpose = OneTimeTokenPurpose.password_reset
    raw = await one_time_tokens.issue(
        db_session, purpose=purpose, user_id=user.id, organization_id=None, ttl_seconds=300
    )
    await recovery._consume(db_session, purpose=purpose, raw_token=raw, user_id=user.id)
    with pytest.raises(recovery.InvalidOrExpiredToken):
        await recovery._consume(db_session, purpose=purpose, raw_token=raw, user_id=user.id)
