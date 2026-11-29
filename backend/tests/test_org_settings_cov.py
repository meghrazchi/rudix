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
@pytest.mark.xfail(
    strict=True,
    reason="org_settings.py:76 PATCH /organization has no admin/owner role check",
)
async def test_viewer_cannot_rename_organization(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.owner)
    _, viewer_headers = await seed_user(db_session, org, OrganizationRole.viewer)
    r = await cov_client.patch(BASE, headers=viewer_headers, json={"name": "Hijacked"})
    assert r.status_code == 403


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="org_settings.py:177 PATCH /organization/settings has no admin/owner role check",
)
async def test_viewer_cannot_change_organization_settings(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.owner)
    _, viewer_headers = await seed_user(db_session, org, OrganizationRole.viewer)
    r = await cov_client.patch(
        f"{BASE}/settings", headers=viewer_headers, json={"analytics_enabled": False}
    )
    assert r.status_code == 403
