"""Team member listing, invitation expiry and knowledge-gap filters (organisation scoped)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.query_analytics.repositories.query_analytics import QueryAnalyticsRepository
from app.domains.team.repositories.invitations import InvitationRepository
from app.domains.team.repositories.team import TeamRepository
from app.models import Organization
from app.models.enums import OrganizationRole


async def _org(db: AsyncSession, slug: str) -> UUID:
    organization = Organization(name=slug, slug=slug)
    db.add(organization)
    await db.flush()
    return organization.id


@pytest_asyncio.fixture
async def org_id(db_session: AsyncSession) -> UUID:
    return await _org(db_session, "team-cov-a")


async def test_list_and_count_members_are_scoped_and_paged(
    db_session: AsyncSession, org_id: UUID
) -> None:
    repo = TeamRepository()
    other_org = await _org(db_session, "team-cov-b")
    for index in range(3):
        user = await repo.create_user(
            db_session,
            organization_id=org_id,
            external_auth_id=f"ext-{index}",
            email=f"m{index}@example.com",
            display_name=f"Member {index}",
        )
        await repo.create_member(
            db_session, organization_id=org_id, user_id=user.id, role=OrganizationRole.member.value
        )
    stranger = await repo.create_user(
        db_session,
        organization_id=other_org,
        external_auth_id="ext-x",
        email="stranger@example.com",
        display_name="Stranger",
    )
    await repo.create_member(
        db_session,
        organization_id=other_org,
        user_id=stranger.id,
        role=OrganizationRole.member.value,
    )

    assert await repo.count_members(db_session, organization_id=org_id) == 3
    assert await repo.count_members(db_session, organization_id=other_org) == 1

    first_page = await repo.list_members(db_session, organization_id=org_id, limit=2, offset=0)
    second_page = await repo.list_members(db_session, organization_id=org_id, limit=2, offset=2)
    assert len(first_page) == 2 and len(second_page) == 1
    listed = {m.id for m in first_page} | {m.id for m in second_page}
    assert len(listed) == 3
    assert all(m.organization_id == org_id for m in first_page + second_page)
    assert {m.user.email for m in first_page + second_page} == {
        "m0@example.com",
        "m1@example.com",
        "m2@example.com",
    }


async def test_expire_stale_only_touches_overdue_pending_invitations(
    db_session: AsyncSession, org_id: UUID
) -> None:
    repo = InvitationRepository()
    now = datetime.now(UTC)

    async def invite(email: str, token: str, expires_at: datetime) -> UUID:
        invitation = await repo.create(
            db_session,
            organization_id=org_id,
            email=email,
            role=OrganizationRole.member.value,
            token_hash=token * 64,
            expires_at=expires_at,
            invited_by_user_id=None,
            member_id=None,
        )
        return invitation.id

    overdue = await invite("a@example.com", "a", now - timedelta(days=1))
    fresh = await invite("b@example.com", "b", now + timedelta(days=1))

    assert await repo.expire_stale(db_session) == 1
    assert await repo.expire_stale(db_session) == 0

    await db_session.commit()
    db_session.expire_all()
    overdue_row = await repo.get(db_session, invitation_id=overdue, organization_id=org_id)
    fresh_row = await repo.get(db_session, invitation_id=fresh, organization_id=org_id)
    assert overdue_row is not None and overdue_row.status == "expired"
    assert fresh_row is not None and fresh_row.status == "pending"


async def test_list_gaps_filters_by_status_and_type(db_session: AsyncSession, org_id: UUID) -> None:
    repo = QueryAnalyticsRepository()
    other_org = await _org(db_session, "team-cov-c")
    await repo.create_gap(db_session, organization_id=org_id, gap_type="no_answer", topic_label="a")
    dismissed = await repo.create_gap(
        db_session, organization_id=org_id, gap_type="no_answer", topic_label="b"
    )
    dismissed.status = "dismissed"
    await repo.create_gap(
        db_session, organization_id=org_id, gap_type="low_confidence", topic_label="c"
    )
    await repo.create_gap(
        db_session, organization_id=other_org, gap_type="no_answer", topic_label="z"
    )
    await db_session.flush()

    _, total = await repo.list_gaps(db_session, organization_id=org_id)
    assert total == 3

    items, total = await repo.list_gaps(db_session, organization_id=org_id, status="open")
    assert total == 2 and {g.topic_label for g in items} == {"a", "c"}

    items, total = await repo.list_gaps(db_session, organization_id=org_id, gap_type="no_answer")
    assert total == 2 and {g.topic_label for g in items} == {"a", "b"}

    items, total = await repo.list_gaps(
        db_session, organization_id=org_id, status="open", gap_type="no_answer", limit=1
    )
    assert total == 1 and [g.topic_label for g in items] == ["a"]

    items, total = await repo.list_gaps(db_session, organization_id=org_id, limit=1, offset=5)
    assert total == 3 and items == []
