# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import admin_api_keys
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/api-keys"


async def _create(client: AsyncClient, headers: dict[str, str], name: str = "CI key") -> dict:
    r = await client.post(BASE, headers=headers, json={"name": name, "scopes": ["documents:read"]})
    assert r.status_code == 201, r.text
    return r.json()


def test_principal_context_guards() -> None:
    def principal(org: str | None, user: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user, organization_id=org, auth_provider="test")

    good = uuid4()
    assert admin_api_keys._org_id(principal(str(good), str(good))) == good
    assert admin_api_keys._user_id(principal(str(good), str(good))) == good
    for org, detail in ((None, "No active organization"), ("nope", "Invalid organization")):
        with pytest.raises(HTTPException) as exc:
            admin_api_keys._org_id(principal(org, str(good)))
        assert exc.value.status_code == 403 and detail in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        admin_api_keys._user_id(principal(str(good), "not-a-uuid"))
    assert exc.value.status_code == 403 and "Invalid principal" in exc.value.detail


@pytest.mark.asyncio
async def test_get_update_revoke_flow_and_conflicts(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    created = await _create(cov_client, headers)
    key_id = created["api_key_id"] if "api_key_id" in created else created["id"]
    url = f"{BASE}/{key_id}"

    r = await cov_client.get(url, headers=headers)
    assert r.status_code == 200
    assert "raw_key" not in r.json()
    assert r.json()["name"] == "CI key"

    r = await cov_client.patch(url, headers=headers, json={"name": "Renamed", "description": "d"})
    assert r.status_code == 200
    assert r.json()["name"] == "Renamed"
    assert r.json()["description"] == "d"

    assert (await cov_client.delete(url, headers=headers)).status_code == 204
    assert (await cov_client.get(url, headers=headers)).json()["status"] == "revoked"

    r = await cov_client.patch(url, headers=headers, json={"name": "Again"})
    assert r.status_code == 409 and r.json()["detail"] == "Cannot update a revoked key"
    r = await cov_client.delete(url, headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Key is already revoked"
    r = await cov_client.post(f"{url}/rotate", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Cannot rotate a revoked key"

    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    for action in ("api_keys.key.created", "api_keys.key.updated", "api_keys.key.revoked"):
        assert action in actions


@pytest.mark.asyncio
async def test_rotate_issues_new_key_and_revokes_old(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    created = await _create(cov_client, headers, "Rotating")
    old_id = created["api_key_id"] if "api_key_id" in created else created["id"]

    r = await cov_client.post(f"{BASE}/{old_id}/rotate", headers=headers)
    assert r.status_code == 201, r.text
    rotated = r.json()
    assert rotated["raw_key"].startswith("rudix_")
    assert rotated["raw_key"] != created["raw_key"]
    assert rotated["name"] == "Rotating"
    assert rotated["scopes"] == ["documents:read"]
    new_id = rotated["api_key_id"] if "api_key_id" in rotated else rotated["id"]
    assert new_id != old_id

    assert (await cov_client.get(f"{BASE}/{old_id}", headers=headers)).json()["status"] == "revoked"
    assert (await cov_client.get(f"{BASE}/{new_id}", headers=headers)).json()["status"] == "active"


@pytest.mark.asyncio
async def test_invalid_and_foreign_key_ids_return_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    created = await _create(cov_client, headers)
    key_id = created["api_key_id"] if "api_key_id" in created else created["id"]

    for target in ("not-a-uuid", str(uuid4()), key_id):
        caller = other_headers if target == key_id else headers
        url = f"{BASE}/{target}"
        assert (await cov_client.get(url, headers=caller)).status_code == 404
        assert (await cov_client.patch(url, headers=caller, json={"name": "x"})).status_code == 404
        assert (await cov_client.delete(url, headers=caller)).status_code == 404
        assert (await cov_client.post(f"{url}/rotate", headers=caller)).status_code == 404
    # the foreign attempts left the key untouched
    assert (await cov_client.get(f"{BASE}/{key_id}", headers=headers)).json()["status"] == "active"
