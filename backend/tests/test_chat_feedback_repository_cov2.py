"""Update, redact and convert paths of ``FeedbackRepository`` (organisation scoped)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.chat.repositories.feedback import FeedbackRepository
from app.models import ChatMessage, ChatSession, Organization, OrganizationMember, User
from app.models.enums import ChatRole, OrganizationRole

repo = FeedbackRepository()


@pytest_asyncio.fixture
async def ids(db_session: AsyncSession) -> tuple[UUID, UUID, UUID]:
    organization = Organization(name="fb-cov", slug="fb-cov")
    db_session.add(organization)
    await db_session.flush()
    user = User(organization_id=organization.id, external_auth_id="fb-u", email="fb@example.com")
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=organization.id, user_id=user.id, role=OrganizationRole.owner.value
        )
    )
    chat = ChatSession(organization_id=organization.id, user_id=user.id, title="t")
    db_session.add(chat)
    await db_session.flush()
    message = ChatMessage(
        chat_session_id=chat.id,
        role=ChatRole.assistant.value,
        content="answer",
    )
    db_session.add(message)
    await db_session.flush()
    return organization.id, user.id, message.id


async def test_upsert_updates_only_provided_fields(
    db_session: AsyncSession, ids: tuple[UUID, UUID, UUID]
) -> None:
    org_id, user_id, message_id = ids
    profile_id = uuid4()
    first = await repo.upsert_feedback(
        db_session,
        message_id=message_id,
        user_id=user_id,
        organization_id=org_id,
        rating="up",
        reason=None,
        comment="first",
        question_text="Q",
        answer_text="A",
        model_name="m1",
    )
    assert first.retain_until is not None

    updated = await repo.upsert_feedback(
        db_session,
        message_id=message_id,
        user_id=user_id,
        organization_id=org_id,
        rating="down",
        reason="wrong",
        comment="second",
        category="accuracy",
        citations_json={"c": 1},
        retrieval_diagnostics_json={"d": 2},
        rag_profile_id=profile_id,
        trust_metadata_json={"t": 3},
        trace_id="trace-1",
        selected_citation_ids=["x"],
    )
    assert updated.id == first.id
    assert (updated.rating, updated.reason, updated.comment, updated.category) == (
        "down",
        "wrong",
        "second",
        "accuracy",
    )
    # Unprovided fields keep their earlier values.
    assert (updated.question_text, updated.answer_text, updated.model_name) == ("Q", "A", "m1")
    assert updated.citations_json == {"c": 1}
    assert updated.retrieval_diagnostics_json == {"d": 2}
    assert updated.rag_profile_id == profile_id
    assert updated.trust_metadata_json == {"t": 3}
    assert updated.trace_id == "trace-1"
    assert updated.selected_citation_ids == ["x"]

    renamed = await repo.upsert_feedback(
        db_session,
        message_id=message_id,
        user_id=user_id,
        organization_id=org_id,
        rating="down",
        reason="wrong",
        comment=None,
        question_text="Q2",
        answer_text="A2",
        model_name="m2",
    )
    assert (renamed.question_text, renamed.answer_text, renamed.model_name) == ("Q2", "A2", "m2")
    assert renamed.citations_json == {"c": 1}


async def test_redact_and_convert_are_scoped_and_report_missing(
    db_session: AsyncSession, ids: tuple[UUID, UUID, UUID]
) -> None:
    org_id, user_id, message_id = ids
    feedback = await repo.upsert_feedback(
        db_session,
        message_id=message_id,
        user_id=user_id,
        organization_id=org_id,
        rating="down",
        reason=None,
        comment="private",
        question_text="Q",
        answer_text="A",
        citations_json={"c": 1},
    )

    assert (
        await repo.redact_feedback(db_session, feedback_id=uuid4(), organization_id=org_id) is None
    )
    assert (
        await repo.redact_feedback(db_session, feedback_id=feedback.id, organization_id=uuid4())
        is None
    )
    redacted = await repo.redact_feedback(
        db_session, feedback_id=feedback.id, organization_id=org_id
    )
    assert redacted is not None and redacted.redacted_at is not None
    assert redacted.comment is None and redacted.question_text is None
    assert redacted.answer_text is None and redacted.citations_json is None

    assert (
        await repo.mark_converted(db_session, feedback_id=uuid4(), eval_question_id=uuid4()) is None
    )
    question_id = uuid4()
    converted = await repo.mark_converted(
        db_session, feedback_id=feedback.id, eval_question_id=question_id
    )
    assert converted is not None and converted.converted_to_eval_question_id == question_id
