"""Bot usage endpoint and disconnect (R09-04, v090-C1)."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.token_codec import create_app_access_token
from app.domains.bots.services.credential_vault import BotCredentialVault
from app.interfaces.http.bots_admin_scopes import _build_usage_days
from app.models.bot import BotInstallation
from app.models.organization import Organization
from app.models.usage import AuditLog
from app.models.user import User
from tests.test_bots_api import (
    _auth_headers,
    _seed_installation_and_mapping,
    _seed_org_user,
    bot_client,  # noqa: F401
)


def _token(user: User, org: Organization) -> str:
    return create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(org.id),
        expires_in_seconds=600,
    )


def _audit(
    *,
    org: Organization,
    installation: BotInstallation,
    action: str,
    user: User | None,
    created_at: datetime,
) -> AuditLog:
    return AuditLog(
        organization_id=org.id,
        user_id=user.id if user is not None else None,
        action=action,
        resource_type="bot_installation",
        resource_id=installation.id,
        metadata_json={"provider": "slack"},
        created_at=created_at,
    )


@pytest.mark.both_dialects
@pytest.mark.asyncio
async def test_usage_counts_outcomes_per_day_and_users(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, admin, member = await _seed_org_user(db_session)
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    other = await _seed_installation_and_mapping(
        db_session, organization=org, user=member, external_workspace_id="T-OTHER"
    )
    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    yesterday = now - timedelta(days=1)
    db_session.add_all(
        [
            _audit(
                org=org,
                installation=installation,
                action="bots.ask.requested",
                user=member,
                created_at=now,
            ),
            _audit(
                org=org,
                installation=installation,
                action="bots.ask.completed",
                user=member,
                created_at=now,
            ),
            _audit(
                org=org,
                installation=installation,
                action="bots.ask.requested",
                user=admin,
                created_at=yesterday,
            ),
            _audit(
                org=org,
                installation=installation,
                action="bots.ask.failed",
                user=admin,
                created_at=yesterday,
            ),
            _audit(
                org=org,
                installation=installation,
                action="bots.ask.rejected_unmapped_user",
                user=None,
                created_at=yesterday,
            ),
            # Outside the window, another installation, and a non-ask action are ignored.
            _audit(
                org=org,
                installation=installation,
                action="bots.ask.requested",
                user=member,
                created_at=now - timedelta(days=40),
            ),
            _audit(
                org=org,
                installation=other,
                action="bots.ask.requested",
                user=member,
                created_at=now,
            ),
            _audit(
                org=org,
                installation=installation,
                action="bots.installation.updated",
                user=admin,
                created_at=now,
            ),
        ]
    )
    await db_session.commit()

    response = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/usage",
        headers=_auth_headers(token=_token(admin, org), organization_id=str(org.id)),
        params={"days": 30},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["days"] == 30
    assert body["totals"] == {
        "requested": 2,
        "completed": 1,
        "failed": 1,
        "rejected_unmapped_user": 1,
    }
    assert body["total_requests"] == 2
    assert body["distinct_users"] == 2
    assert body["last_activity_at"] is not None
    days = {item["day"]: item for item in body["daily"]}
    assert days[now.date().isoformat()]["outcomes"] == {"requested": 1, "completed": 1}
    assert days[yesterday.date().isoformat()]["total"] == 3

    too_long = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/usage",
        headers=_auth_headers(token=_token(admin, org), organization_id=str(org.id)),
        params={"days": 91},
    )
    assert too_long.status_code == 422


@pytest.mark.asyncio
async def test_usage_is_empty_without_activity(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, admin, member = await _seed_org_user(db_session)
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    response = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/usage",
        headers=_auth_headers(token=_token(admin, org), organization_id=str(org.id)),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["daily"] == []
    assert body["distinct_users"] == 0
    assert body["last_activity_at"] is None


@pytest.mark.asyncio
async def test_usage_is_organisation_scoped_and_admin_only(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _, member = await _seed_org_user(db_session)
    other_org, other_admin, _ = await _seed_org_user(db_session)
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    db_session.add(
        _audit(
            org=org,
            installation=installation,
            action="bots.ask.requested",
            user=member,
            created_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    cross = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/usage",
        headers=_auth_headers(
            token=_token(other_admin, other_org), organization_id=str(other_org.id)
        ),
    )
    assert cross.status_code == 404
    assert "requested" not in cross.text

    as_member = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/usage",
        headers=_auth_headers(token=_token(member, org), organization_id=str(org.id)),
    )
    assert as_member.status_code == 403

    not_a_uuid = await bot_client.get(
        "/api/v1/admin/bots/installations/not-a-uuid/usage",
        headers=_auth_headers(
            token=_token(other_admin, other_org), organization_id=str(other_org.id)
        ),
    )
    assert not_a_uuid.status_code == 404


def test_build_usage_days_sums_repeated_outcomes() -> None:
    day = datetime(2026, 11, 1, tzinfo=UTC).date()
    daily, totals = _build_usage_days(
        [(day, "bots.ask.requested", 2), (day, "bots.ask.requested", 1)]
    )
    assert totals == {"requested": 3}
    assert daily[0].outcomes == {"requested": 3}
    assert daily[0].total == 3


@pytest.mark.asyncio
async def test_disconnect_disables_and_clears_credential(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, admin, member = await _seed_org_user(db_session)
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    await BotCredentialVault().store_bot_token(
        db_session, installation=installation, bot_token="xoxb-secret", scopes=["chat:write"]
    )
    await db_session.commit()

    member_attempt = await bot_client.post(
        f"/api/v1/admin/bots/installations/{installation.id}/disconnect",
        headers=_auth_headers(token=_token(member, org), organization_id=str(org.id)),
    )
    assert member_attempt.status_code == 403

    response = await bot_client.post(
        f"/api/v1/admin/bots/installations/{installation.id}/disconnect",
        headers=_auth_headers(token=_token(admin, org), organization_id=str(org.id)),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "disabled"
    assert body["credential"]["configured"] is False
    assert "xoxb-secret" not in response.text
    refreshed = await db_session.get(BotInstallation, installation.id)
    assert refreshed is not None
    await db_session.refresh(refreshed)
    assert refreshed.encrypted_bot_token is None
    actions = {row.action for row in (await db_session.execute(select(AuditLog))).scalars()}
    assert "bots.installation.disconnected" in actions
