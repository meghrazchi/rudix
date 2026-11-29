# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_principal, seed_user

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/organization"


@pytest.mark.asyncio
async def test_get_and_patch_organization_profile(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)

    r = await cov_client.get(BASE, headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == str(org.id)
    assert body["name"] == "Cov Org"
    assert body["slug"] == org.slug
    assert body["domain_allowlist"] == []
    assert body["created_at"] is not None

    r = await cov_client.patch(BASE, headers=headers, json={"name": "Renamed Org"})
    assert r.status_code == 200
    assert r.json()["name"] == "Renamed Org"
    assert r.json()["slug"] == org.slug

    r = await cov_client.patch(BASE, headers=headers, json={"slug": "renamed-slug"})
    assert r.json()["slug"] == "renamed-slug"
    assert r.json()["name"] == "Renamed Org"
    assert (await cov_client.get(BASE, headers=headers)).json()["slug"] == "renamed-slug"

    assert (await cov_client.get(BASE)).status_code == 401


@pytest.mark.asyncio
async def test_organization_settings_toggle_analytics(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.get(f"{BASE}/settings", headers=headers)
    assert r.status_code == 200
    initial = r.json()["analytics_enabled"]
    assert r.json()["default_member_role"] == "member"
    assert r.json()["mcp_access"] is False

    r = await cov_client.patch(
        f"{BASE}/settings", headers=headers, json={"analytics_enabled": not initial}
    )
    assert r.status_code == 200
    assert r.json()["analytics_enabled"] is (not initial)
    r = await cov_client.patch(f"{BASE}/settings", headers=headers, json={})
    assert r.json()["analytics_enabled"] is (not initial)
    assert (await cov_client.get(f"{BASE}/settings", headers=headers)).json()[
        "analytics_enabled"
    ] is (not initial)


@pytest.mark.asyncio
async def test_settings_are_scoped_to_the_callers_organization(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org_a, headers_a = await seed_principal(db_session, OrganizationRole.admin)
    org_b = await seed_org(db_session, "Other Org")
    await db_session.commit()

    r = await cov_client.patch(BASE, headers=headers_a, json={"name": "Only A"})
    assert r.status_code == 200
    await db_session.refresh(org_b)
    assert org_b.name == "Other Org"
    await db_session.refresh(org_a)
    assert org_a.name == "Only A"


@pytest.mark.asyncio
async def test_ingestion_defaults_endpoints(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.member)
    for method in (cov_client.get, cov_client.patch):
        r = await method(f"{BASE}/ingestion", headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert body["allowed_file_types"] == ["pdf", "docx", "txt", "md", "csv", "xlsx"]
        assert body["max_upload_size_mb"] == 100
        assert body["duplicate_handling"] == "skip"
    assert (await cov_client.get(f"{BASE}/ingestion")).status_code == 401


@pytest.mark.asyncio
async def test_viewer_cannot_rename_organization(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.owner)
    _, viewer_headers = await seed_user(db_session, org, OrganizationRole.viewer)
    r = await cov_client.patch(BASE, headers=viewer_headers, json={"name": "Hijacked"})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_viewer_cannot_change_organization_settings(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.owner)
    _, viewer_headers = await seed_user(db_session, org, OrganizationRole.viewer)
    r = await cov_client.patch(
        f"{BASE}/settings", headers=viewer_headers, json={"analytics_enabled": False}
    )
    assert r.status_code == 403


_NON_ADMIN_ROLES = [
    OrganizationRole.member,
    OrganizationRole.viewer,
    OrganizationRole.reviewer,
    OrganizationRole.developer,
    OrganizationRole.security_admin,
    OrganizationRole.billing_admin,
]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", _NON_ADMIN_ROLES)
async def test_non_admin_roles_cannot_write_organization_profile_or_settings(
    cov_client: AsyncClient, db_session: AsyncSession, role: OrganizationRole
) -> None:
    """Security regression: profile/settings writes are owner/admin only; reads stay open."""
    _, org, owner_headers = await seed_principal(db_session, OrganizationRole.owner)
    _, headers = await seed_user(db_session, org, role)
    before = (await cov_client.get(f"{BASE}/settings", headers=owner_headers)).json()

    r = await cov_client.patch(BASE, headers=headers, json={"name": "Hijacked", "slug": "hj"})
    assert r.status_code == 403
    assert r.json()["detail"] == "Insufficient role for requested operation"
    r = await cov_client.patch(
        f"{BASE}/settings",
        headers=headers,
        json={"analytics_enabled": not before["analytics_enabled"]},
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Insufficient role for requested operation"

    profile = await cov_client.get(BASE, headers=headers)
    assert profile.status_code == 200
    assert profile.json()["name"] == "Cov Org"
    assert profile.json()["slug"] == org.slug
    settings_now = await cov_client.get(f"{BASE}/settings", headers=headers)
    assert settings_now.status_code == 200
    assert settings_now.json()["analytics_enabled"] is before["analytics_enabled"]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", [OrganizationRole.owner, OrganizationRole.admin])
async def test_owner_and_admin_can_write_organization_profile_and_settings(
    cov_client: AsyncClient, db_session: AsyncSession, role: OrganizationRole
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.owner)
    _, headers = await seed_user(db_session, org, role)
    r = await cov_client.patch(BASE, headers=headers, json={"name": "Renamed"})
    assert r.status_code == 200 and r.json()["name"] == "Renamed"
    r = await cov_client.patch(f"{BASE}/settings", headers=headers, json={})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_admin_of_another_organization_only_changes_its_own(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org_a, headers_a = await seed_principal(db_session, OrganizationRole.owner)
    _, _, headers_b = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.patch(
        BASE, headers={**headers_b, "X-Organization-ID": str(org_a.id)}, json={"name": "Cross"}
    )
    assert r.status_code in (200, 401, 403, 404)
    assert (await cov_client.get(BASE, headers=headers_a)).json()["name"] == "Cov Org"
