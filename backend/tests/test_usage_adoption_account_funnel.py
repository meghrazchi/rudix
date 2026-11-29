"""Account funnel steps in the usage and adoption report (0.9.0, A1, extends F353)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.services.usage_adoption_account_funnel import (
    ACCOUNT_FUNNEL_STEPS,
    build_account_funnel,
)
from app.domains.admin.services.usage_adoption_service import (
    UsageAdoptionFilters,
    UsageAdoptionService,
)
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_invitation import OrganizationInvitation
from app.models.user import User
from tests.test_usage_adoption_f353 import (
    _auth,
    _make_org,
    _make_user,
    _token,
    usage_adoption_client,  # noqa: F401 - fixture
)

_service = UsageAdoptionService()


def _invitation(org: Organization, user: User, *, accepted: bool) -> OrganizationInvitation:
    return OrganizationInvitation(
        organization_id=org.id,
        email=user.email.upper(),  # stored case does not matter
        role="member",
        token_hash=uuid4().hex + uuid4().hex,
        status="accepted" if accepted else "pending",
        expires_at=datetime.now(UTC) + timedelta(days=7),
        accepted_by_user_id=user.id if accepted else None,
    )


def _session(org: Organization, user: User) -> AuthRefreshSession:
    return AuthRefreshSession(
        organization_id=org.id,
        user_id=user.id,
        session_id=uuid4(),
        refresh_token_hash=uuid4().hex + uuid4().hex,
        refresh_token_jti=uuid4().hex,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


async def _seed_funnel(db: AsyncSession) -> tuple[Organization, User]:
    org = await _make_org(db)
    admin = await _make_user(db, org)
    invited = await _make_user(db, org, role=OrganizationRole.member.value)
    accepted = await _make_user(db, org, role=OrganizationRole.member.value)
    verified = await _make_user(db, org, role=OrganizationRole.member.value)
    signed_in = await _make_user(db, org, role=OrganizationRole.member.value)
    db.add(_invitation(org, invited, accepted=False))
    for user in (accepted, verified, signed_in):
        db.add(_invitation(org, user, accepted=True))
    for user in (verified, signed_in):
        user.email_verified_at = datetime.now(UTC)
    db.add(_session(org, signed_in))
    # Another organisation's rows never count.
    other = await _make_org(db)
    db.add(_session(other, invited))
    await db.commit()
    return org, admin


async def test_account_funnel_counts_each_step(db_session: AsyncSession) -> None:
    org, _ = await _seed_funnel(db_session)
    steps = await _service.get_account_funnel(
        db_session, organization_id=org.id, filters=UsageAdoptionFilters()
    )
    assert [step.step for step in steps] == [key for key, _ in ACCOUNT_FUNNEL_STEPS]
    assert {step.group for step in steps} == {"account"}
    assert [step.users_reached for step in steps] == [4, 3, 2, 1]
    assert [step.drop_off_rate for step in steps] == [None, 0.25, 0.3333, 0.5]


async def test_account_funnel_counts_scim_and_sso_users_as_verified(
    db_session: AsyncSession,
) -> None:
    org = await _make_org(db_session)
    scim = await _make_user(db_session, org, role=OrganizationRole.member.value)
    sso = await _make_user(db_session, org, role=OrganizationRole.member.value)
    manual = await _make_user(db_session, org, role=OrganizationRole.member.value)
    scim.provisioned_by = "scim"
    sso.provisioned_by = "sso"
    for user in (scim, sso, manual):
        db_session.add(_invitation(org, user, accepted=True))
    await db_session.commit()
    steps = await _service.get_account_funnel(
        db_session, organization_id=org.id, filters=UsageAdoptionFilters()
    )
    reached = {step.step: step.users_reached for step in steps}
    # Neither has email_verified_at; the unverified manual user does not count.
    assert reached["accepted_invitation"] == 3
    assert reached["verified_email"] == 2


async def test_account_funnel_respects_the_role_filter(db_session: AsyncSession) -> None:
    org, _ = await _seed_funnel(db_session)
    viewers = await _service.get_account_funnel(
        db_session, organization_id=org.id, filters=UsageAdoptionFilters(role="viewer")
    )
    assert [step.users_reached for step in viewers] == [0, 0, 0, 0]


def test_build_account_funnel_with_an_empty_cohort() -> None:
    steps = build_account_funnel({}, set())
    assert [step.users_reached for step in steps] == [0, 0, 0, 0]
    assert all(step.drop_off_rate is None for step in steps)


async def test_charts_and_funnel_routes_add_the_account_steps(
    usage_adoption_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, admin = await _seed_funnel(db_session)
    headers = _auth(_token(str(admin.id), str(org.id)))

    funnel = await usage_adoption_client.get("/api/v1/admin/usage-adoption/funnel", headers=headers)
    assert funnel.status_code == 200
    rows = funnel.json()
    assert [row["group"] for row in rows[:9]] == ["activation"] * 9
    assert [row["step"] for row in rows[9:]] == [key for key, _ in ACCOUNT_FUNNEL_STEPS]

    charts = await usage_adoption_client.get("/api/v1/admin/usage-adoption/charts", headers=headers)
    assert charts.status_code == 200
    body = charts.json()
    assert len(body["funnel"]) == 9
    assert [row["users_reached"] for row in body["account_funnel"]] == [4, 3, 2, 1]
