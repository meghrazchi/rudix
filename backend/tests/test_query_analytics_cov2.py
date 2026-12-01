# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_principal, seed_user

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.query_analytics.services.query_analytics_service import (
    QueryAnalyticsService,
    _range_bounds,
)
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import OrganizationRole
from app.models.message_feedback import MessageFeedback
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/query-analytics"


async def _seed_assistant_messages(
    db: AsyncSession, org_id: object, user: User, scores: list[float | None]
) -> list[ChatMessage]:
    session = ChatSession(organization_id=org_id, user_id=user.id, title="t")
    db.add(session)
    await db.flush()
    rows: list[ChatMessage] = []
    for score in scores:
        row = ChatMessage(
            chat_session_id=session.id,
            role="assistant",
            content="some answer",
            confidence_score=score,
        )
        db.add(row)
        rows.append(row)
    await db.flush()
    return rows


async def _seed_feedback(
    db: AsyncSession,
    org_id: object,
    user: User,
    message: ChatMessage,
    *,
    category: str | None,
    reason: str | None = None,
    rating: str = "down",
) -> None:
    db.add(
        MessageFeedback(
            message_id=message.id,
            user_id=user.id,
            organization_id=org_id,
            rating=rating,
            category=category,
            reason=reason,
        )
    )
    await db.flush()


def test_range_bounds_rejects_inverted_range() -> None:
    today = datetime.now(UTC).date()
    with pytest.raises(ValueError, match="from must be less than or equal to to"):
        _range_bounds(today, today - timedelta(days=1))
    assert _range_bounds(today, today) == (today, today)


@pytest.mark.asyncio
async def test_summary_collects_feedback_reasons(db_session: AsyncSession) -> None:
    org = await seed_org(db_session)
    user, _ = await seed_user(db_session, org)
    (msg,) = await _seed_assistant_messages(db_session, org.id, user, [0.9])
    await _seed_feedback(db_session, org.id, user, msg, category=None, reason="wrong_answer")
    result = await QueryAnalyticsService().build_summary(db_session, organization_id=org.id)
    assert [(r.category, r.count) for r in result.top_feedback_reasons] == [("wrong_answer", 1)]
    assert result.top_feedback_categories == []


@pytest.mark.asyncio
async def test_trends_bucket_messages_and_negative_feedback_per_day(
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    other = await seed_org(db_session)
    user, _ = await seed_user(db_session, org)
    msgs = await _seed_assistant_messages(db_session, org.id, user, [None, 0.2, 0.8])
    await _seed_assistant_messages(db_session, other.id, user, [0.1])
    await _seed_feedback(db_session, org.id, user, msgs[2], category="wrong_answer")
    await _seed_feedback(db_session, org.id, user, msgs[1], category=None, rating="up")

    today = datetime.now(UTC).date()
    result = await QueryAnalyticsService().build_trends(
        db_session,
        organization_id=org.id,
        from_date=today - timedelta(days=1),
        to_date=today + timedelta(days=1),
    )
    assert len(result.points) == 3
    by_day = {p.date: p for p in result.points}
    point = by_day[today]
    assert point.total_queries == 3
    assert point.unanswered == 1
    assert point.low_confidence == 1
    assert point.negative_feedback == 1
    assert point.avg_confidence == 0.5
    assert by_day[today - timedelta(days=1)].total_queries == 0


@pytest.mark.asyncio
async def test_update_gap_applies_every_field_and_missing_gap_is_none(
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    service = QueryAnalyticsService()
    assert (
        await service.update_gap(db_session, organization_id=org.id, gap_id=uuid4(), status="x")
        is None
    )
    assert (
        await service.convert_gap(
            db_session, organization_id=org.id, gap_id=uuid4(), target="eval_case"
        )
        is None
    )
    gap = await service.create_gap(
        db_session, organization_id=org.id, gap_type="no_answer", topic_label="T"
    )
    doc_id = uuid4()
    updated = await service.update_gap(
        db_session,
        organization_id=org.id,
        gap_id=UUID(gap.gap_id),
        status="in_review",
        reviewer_notes="looked at it",
        linked_document_id=doc_id,
        description="new description",
    )
    assert updated is not None
    assert updated.status == "in_review"
    assert updated.reviewer_notes == "looked at it"
    assert updated.linked_document_id == str(doc_id)
    assert updated.description == "new description"
    # another organization cannot touch the gap
    other = await seed_org(db_session)
    assert (
        await service.update_gap(
            db_session, organization_id=other.id, gap_id=UUID(gap.gap_id), status="resolved"
        )
        is None
    )


@pytest.mark.asyncio
async def test_detect_gaps_creates_then_skips_duplicates(db_session: AsyncSession) -> None:
    org = await seed_org(db_session)
    user, _ = await seed_user(db_session, org)
    msgs = await _seed_assistant_messages(
        db_session, org.id, user, [None, None, None, 0.1, 0.2, 0.3]
    )
    for msg in msgs[:3]:
        await _seed_feedback(db_session, org.id, user, msg, category="missing_document")
    service = QueryAnalyticsService()

    first = await service.detect_gaps(db_session, organization_id=org.id)
    assert (first.detected, first.created, first.skipped_duplicates) == (3, 3, 0)
    listing = await service.list_gaps(db_session, organization_id=org.id)
    by_type = {g.gap_type: g for g in listing.items}
    assert set(by_type) == {"low_confidence", "no_answer", "bad_feedback"}
    assert by_type["bad_feedback"].topic_label == "Missing document"
    assert by_type["bad_feedback"].occurrence_count == 3
    assert by_type["no_answer"].occurrence_count == 3
    assert by_type["low_confidence"].avg_confidence == pytest.approx(0.2)

    second = await service.detect_gaps(db_session, organization_id=org.id)
    assert (second.detected, second.created, second.skipped_duplicates) == (3, 0, 3)


@pytest.mark.asyncio
async def test_detect_endpoint_and_gap_404s(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    await _seed_assistant_messages(db_session, org.id, user, [None, None])
    resp = await cov_client.post(
        f"{BASE}/gaps/detect", headers=headers, json={"min_occurrences": 2}
    )
    assert resp.status_code == 200
    assert resp.json() == {"detected": 1, "created": 1, "skipped_duplicates": 0}

    missing = uuid4()
    patch = await cov_client.patch(
        f"{BASE}/gaps/{missing}", headers=headers, json={"status": "resolved"}
    )
    assert patch.status_code == 404
    assert patch.json()["detail"] == "Knowledge gap not found"
    convert = await cov_client.post(
        f"{BASE}/gaps/{missing}/convert", headers=headers, json={"target": "eval_case"}
    )
    assert convert.status_code == 404
    assert convert.json()["detail"] == "Knowledge gap not found"


def test_org_helper_rejects_empty_and_malformed_organization() -> None:
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.interfaces.http.query_analytics import _org_id

    org_id = uuid4()
    assert _org_id(SimpleNamespace(organization_id=str(org_id))) == org_id  # type: ignore[arg-type]
    for bad, detail in (
        ("", "No active organization context"),
        (None, "No active organization context"),
        ("nope", "Invalid organization context"),
    ):
        with pytest.raises(HTTPException) as exc:
            _org_id(SimpleNamespace(organization_id=bad))  # type: ignore[arg-type]
        assert (exc.value.status_code, exc.value.detail) == (403, detail)
