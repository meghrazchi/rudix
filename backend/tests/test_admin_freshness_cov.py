# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

URL = "/api/v1/admin/settings/freshness-thresholds"


@pytest.mark.asyncio
async def test_defaults_when_no_policy_row(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.get(URL, headers=headers)
    assert r.status_code == 200
    assert r.json() == {
        "organization_id": str(org.id),
        "warn_stale_after_days": None,
        "warn_unreviewed_after_days": None,
        "auto_exclude_deprecated": True,
        "auto_exclude_expired": True,
        "label": None,
        "updated_at": None,
    }


@pytest.mark.asyncio
async def test_patch_creates_then_updates_policy(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.owner)

    r = await cov_client.patch(
        URL,
        headers=headers,
        json={"warn_stale_after_days": 30, "auto_exclude_expired": False, "label": "Strict"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["warn_stale_after_days"] == 30
    assert body["auto_exclude_expired"] is False
    assert body["auto_exclude_deprecated"] is True
    assert body["label"] == "Strict"

    # only provided fields change; explicit null clears a days threshold
    r = await cov_client.patch(
        URL, headers=headers, json={"warn_unreviewed_after_days": 45, "warn_stale_after_days": None}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["warn_stale_after_days"] is None
    assert body["warn_unreviewed_after_days"] == 45
    assert body["auto_exclude_expired"] is False
    assert body["label"] == "Strict"
    assert body["updated_at"] is not None

    assert (await cov_client.get(URL, headers=headers)).json()["warn_unreviewed_after_days"] == 45


@pytest.mark.asyncio
async def test_patch_validates_bounds_and_roles(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    for bad in (
        {"warn_stale_after_days": 0},
        {"warn_stale_after_days": 4000},
        {"label": "x" * 256},
    ):
        assert (await cov_client.patch(URL, headers=headers, json=bad)).status_code == 422

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    assert (await cov_client.get(URL, headers=member_headers)).status_code == 403
    assert (await cov_client.patch(URL, headers=member_headers, json={})).status_code == 403
    assert (await cov_client.get(URL)).status_code == 401


@pytest.mark.asyncio
async def test_policies_are_isolated_per_organization(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers_a = await seed_principal(db_session, OrganizationRole.admin)
    _, _, headers_b = await seed_principal(db_session, OrganizationRole.admin)
    await cov_client.patch(URL, headers=headers_a, json={"warn_stale_after_days": 10})
    r = await cov_client.get(URL, headers=headers_b)
    assert r.json()["warn_stale_after_days"] is None


@pytest.mark.asyncio
async def test_patch_null_boolean_does_not_crash(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    await cov_client.patch(URL, headers=headers, json={"label": "x"})
    r = await cov_client.patch(URL, headers=headers, json={"auto_exclude_deprecated": None})
    assert r.status_code in (200, 422)
    assert r.json()["auto_exclude_deprecated"] is True


@pytest.mark.asyncio
async def test_first_patch_with_null_boolean_uses_default(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.patch(
        URL, headers=headers, json={"auto_exclude_expired": None, "auto_exclude_deprecated": False}
    )
    assert r.status_code == 200
    assert r.json()["auto_exclude_expired"] is True
    assert r.json()["auto_exclude_deprecated"] is False
