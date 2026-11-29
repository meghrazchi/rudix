# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import admin_service_accounts as sa
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/service-accounts"


def _id(body: dict) -> str:
    return str(body.get("service_account_id") or body.get("account_id") or body["id"])


def _token_id(body: dict) -> str:
    return str(body.get("token_id") or body["id"])


async def _account(client: AsyncClient, headers: dict[str, str], name: str = "ci-bot") -> dict:
    r = await client.post(BASE, headers=headers, json={"name": name, "scopes": ["documents:read"]})
    assert r.status_code == 201, r.text
    return r.json()


def test_helper_guards() -> None:
    good = uuid4()

    def principal(org: str | None, user: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user, organization_id=org, auth_provider="test")

    assert sa._org_id(principal(str(good), str(good))) == good
    for org, detail in ((None, "No active organization"), ("x", "Invalid organization")):
        with pytest.raises(HTTPException) as exc:
            sa._org_id(principal(org, str(good)))
        assert exc.value.status_code == 403 and detail in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        sa._user_id(principal(str(good), "bad"))
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        sa._parse_uuid("bad", "Token")
    assert exc.value.status_code == 404 and exc.value.detail == "Token not found"


@pytest.mark.asyncio
async def test_deactivate_reactivate_state_machine(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    acct = await _account(cov_client, headers)
    url = f"{BASE}/{_id(acct)}"

    r = await cov_client.post(f"{url}/reactivate", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Service account is already active"

    r = await cov_client.post(f"{url}/deactivate", headers=headers)
    assert r.status_code == 200 and r.json()["is_active"] is False
    r = await cov_client.post(f"{url}/deactivate", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Service account is already inactive"

    r = await cov_client.post(f"{url}/tokens", headers=headers, json={"name": "t1"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Cannot issue tokens for an inactive service account"

    r = await cov_client.post(f"{url}/reactivate", headers=headers)
    assert r.status_code == 200 and r.json()["is_active"] is True


@pytest.mark.asyncio
async def test_token_lifecycle_and_conflicts(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    acct = await _account(cov_client, headers)
    url = f"{BASE}/{_id(acct)}"

    r = await cov_client.post(f"{url}/tokens", headers=headers, json={"name": "deploy"})
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["raw_token"].startswith("svc_")
    token_id = _token_id(created)

    listing = (await cov_client.get(f"{url}/tokens", headers=headers)).json()
    assert listing["total"] == 1
    assert "raw_token" not in listing["items"][0]

    r = await cov_client.post(f"{url}/tokens/{token_id}/rotate", headers=headers)
    assert r.status_code == 201, r.text
    rotated = r.json()
    assert rotated["raw_token"] != created["raw_token"]
    assert rotated["name"] == "deploy"

    r = await cov_client.post(f"{url}/tokens/{token_id}/rotate", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Cannot rotate a revoked token"
    r = await cov_client.delete(f"{url}/tokens/{token_id}", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Token is already revoked"

    new_id = _token_id(rotated)
    assert (await cov_client.delete(f"{url}/tokens/{new_id}", headers=headers)).status_code == 204

    for method, suffix in (("delete", ""), ("post", "/rotate")):
        r = await getattr(cov_client, method)(f"{url}/tokens/{uuid4()}{suffix}", headers=headers)
        assert r.status_code == 404 and r.json()["detail"] == "Token not found"
        r = await getattr(cov_client, method)(f"{url}/tokens/bad{suffix}", headers=headers)
        assert r.status_code == 404

    # rotation is refused once the account is deactivated
    await cov_client.post(f"{url}/deactivate", headers=headers)
    r = await cov_client.post(f"{url}/tokens/{new_id}/rotate", headers=headers)
    assert r.status_code == 409
    assert r.json()["detail"] == "Cannot rotate tokens for an inactive service account"


@pytest.mark.asyncio
async def test_foreign_and_unknown_accounts_return_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    acct = await _account(cov_client, headers)
    mine = _id(acct)

    for target, caller in ((mine, other_headers), (str(uuid4()), headers), ("junk", headers)):
        url = f"{BASE}/{target}"
        assert (await cov_client.get(url, headers=caller)).status_code == 404
        assert (await cov_client.patch(url, headers=caller, json={"name": "x"})).status_code == 404
        assert (await cov_client.post(f"{url}/deactivate", headers=caller)).status_code == 404
        assert (await cov_client.post(f"{url}/reactivate", headers=caller)).status_code == 404
        assert (await cov_client.get(f"{url}/tokens", headers=caller)).status_code == 404
        r = await cov_client.post(f"{url}/tokens", headers=caller, json={"name": "t"})
        assert r.status_code == 404
        assert (
            await cov_client.delete(f"{url}/tokens/{uuid4()}", headers=caller)
        ).status_code == 404
        assert (
            await cov_client.post(f"{url}/tokens/{uuid4()}/rotate", headers=caller)
        ).status_code == 404
    assert (await cov_client.get(f"{BASE}/{mine}", headers=headers)).json()["is_active"] is True
    assert (await cov_client.get(BASE, headers=other_headers)).json()["total"] == 0
