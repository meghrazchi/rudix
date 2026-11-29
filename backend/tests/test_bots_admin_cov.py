# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_principal, seed_user

from uuid import uuid4

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/bots"


def _install(workspace: str = "T-COV", **extra: object) -> dict[str, object]:
    return {"provider": "slack", "external_workspace_id": workspace, **extra}


async def _create(client: AsyncClient, headers: dict[str, str], **kw: object) -> dict:
    r = await client.post(f"{BASE}/installations", headers=headers, json=_install(**kw))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.asyncio
async def test_installation_create_upserts_same_workspace(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)

    first = await _create(
        cov_client,
        headers,
        display_name="  Main  ",
        default_source_scope={"mode": "collections", "collection_ids": [str(uuid4())]},
    )
    assert first["display_name"] == "Main"
    assert first["status"] == "enabled"
    assert first["default_source_scope"]["mode"] == "collections"
    assert first["credential"]["configured"] is False

    again = await _create(cov_client, headers, display_name="Renamed", status="disabled")
    assert again["id"] == first["id"]
    assert again["display_name"] == "Renamed"
    assert again["status"] == "disabled"

    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "bots.installation.created" in actions
    assert "bots.installation.updated" in actions

    assert (await cov_client.get(f"{BASE}/installations", headers=other_headers)).json() == {
        "items": [],
        "total": 0,
    }


@pytest.mark.asyncio
async def test_installation_update_and_not_found_cases(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    inst = await _create(cov_client, headers, default_source_scope={"mode": "uploaded"})
    url = f"{BASE}/installations/{inst['id']}"

    r = await cov_client.patch(url, headers=headers, json={"display_name": "Updated"})
    assert r.status_code == 200
    assert r.json()["display_name"] == "Updated"
    assert r.json()["default_source_scope"]["mode"] == "uploaded"  # untouched when omitted

    r = await cov_client.patch(url, headers=headers, json={"default_source_scope": None})
    assert r.status_code == 200
    assert r.json()["default_source_scope"] is None

    r = await cov_client.patch(url, headers=headers, json={"config": {"api_token": "x"}})
    assert r.status_code == 422

    assert (await cov_client.patch(url, headers=other_headers, json={})).status_code == 404
    assert (
        await cov_client.patch(f"{BASE}/installations/{uuid4()}", headers=headers, json={})
    ).status_code == 404
    r = await cov_client.patch(f"{BASE}/installations/nope", headers=headers, json={})
    assert r.status_code == 404 and r.json()["detail"] == "Installation not found"

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    assert (await cov_client.patch(url, headers=member_headers, json={})).status_code == 403


@pytest.mark.asyncio
async def test_credential_update_clear_and_isolation(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.owner)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.owner)
    inst = await _create(cov_client, headers)
    url = f"{BASE}/installations/{inst['id']}/credential"

    r = await cov_client.put(
        url, headers=headers, json={"bot_token": "xoxb-very-secret", "scopes": ["chat:write"]}
    )
    assert r.status_code == 200
    assert r.json()["configured"] is True
    assert "xoxb-very-secret" not in r.text

    assert (
        await cov_client.put(url, headers=headers, json={"bot_token": "   "})
    ).status_code == 422
    assert (
        await cov_client.put(url, headers=other_headers, json={"bot_token": "tok"})
    ).status_code == 404
    assert (await cov_client.delete(url, headers=other_headers)).status_code == 404
    assert (
        await cov_client.delete(f"{BASE}/installations/bad/credential", headers=headers)
    ).status_code == 404

    r = await cov_client.delete(url, headers=headers)
    assert r.status_code == 200
    assert r.json()["configured"] is False
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "bots.credential.updated" in actions and "bots.credential.cleared" in actions
    audit = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "bots.credential.updated")
        )
    ).scalar_one()
    assert "xoxb-very-secret" not in str(audit.metadata_json)


@pytest.mark.asyncio
async def test_user_mapping_upsert_list_and_validation(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    colleague, _ = await seed_user(db_session, org, OrganizationRole.member)
    outsider_org = await seed_org(db_session, "Outsider")
    outsider, _ = await seed_user(db_session, outsider_org, OrganizationRole.member)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    inst = await _create(cov_client, headers)
    url = f"{BASE}/installations/{inst['id']}/mappings"

    assert (await cov_client.get(url, headers=headers)).json() == {"items": [], "total": 0}

    r = await cov_client.put(
        url,
        headers=headers,
        json={
            "external_user_id": "U123",
            "rudix_user_id": str(colleague.id),
            "external_email": " Person@Example.COM ",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["rudix_user_id"] == str(colleague.id)
    assert r.json()["external_email"] == "person@example.com"
    assert r.json()["status"] == "active"

    r = await cov_client.get(url, headers=headers)
    assert r.json()["total"] == 1

    # upsert on the same external user updates rather than duplicates
    r = await cov_client.put(
        url,
        headers=headers,
        json={"external_user_id": "U123", "rudix_user_id": str(colleague.id), "status": "disabled"},
    )
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert (await cov_client.get(url, headers=headers)).json()["total"] == 1

    body = {"external_user_id": "U9", "rudix_user_id": str(outsider.id)}
    r = await cov_client.put(url, headers=headers, json=body)
    assert r.status_code == 404
    assert r.json()["detail"] == "Rudix user not found in this organization"
    r = await cov_client.put(
        url, headers=headers, json={"external_user_id": "U9", "rudix_user_id": "not-a-uuid"}
    )
    assert r.status_code == 404 and r.json()["detail"] == "Mapping target not found"
    r = await cov_client.put(
        f"{BASE}/installations/{uuid4()}/mappings",
        headers=headers,
        json={"external_user_id": "U9", "rudix_user_id": str(colleague.id)},
    )
    assert r.status_code == 404 and r.json()["detail"] == "Installation not found"

    assert (await cov_client.get(url, headers=other_headers)).status_code == 404
    assert (
        await cov_client.get(f"{BASE}/installations/zzz/mappings", headers=headers)
    ).status_code == 404
    r = await cov_client.put(url, headers=other_headers, json=body)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_slack_oauth_start_and_callback_validation(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)

    monkeypatch.setattr(settings, "bot_slack_client_id", None)
    r = await cov_client.post(f"{BASE}/slack/oauth/start", headers=headers, json={})
    assert r.status_code == 400
    assert r.json()["detail"] == "Slack OAuth client ID is not configured"

    monkeypatch.setattr(settings, "bot_slack_client_id", "cid-123")
    monkeypatch.setattr(settings, "bot_slack_client_secret", SecretStr("shh"))
    r = await cov_client.post(
        f"{BASE}/slack/oauth/start",
        headers=headers,
        json={"scopes": ["chat:write", "commands"], "redirect_uri": "https://app.test/cb"},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "Slack OAuth redirect URI must be the configured callback URL"

    r = await cov_client.post(
        f"{BASE}/slack/oauth/start",
        headers=headers,
        json={"scopes": ["chat:write", "commands"]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "cid-123" in body["authorization_url"]
    assert body["state"] and body["redirect_uri"].endswith("/bots/slack/oauth/callback")
    assert set(body["scopes"]) == {"chat:write", "commands"}
    assert body["expires_in_seconds"] > 0
    assert "shh" not in r.text

    assert (await cov_client.get("/api/v1/bots/slack/oauth/callback")).status_code == 400
    r = await cov_client.get("/api/v1/bots/slack/oauth/callback", params={"state": "garbage"})
    assert r.status_code == 400
    r = await cov_client.get(
        "/api/v1/bots/slack/oauth/callback",
        params={"state": body["state"], "error": "access_denied"},
    )
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_workspace_connected_to_other_org_returns_409(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, owner_org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    first = await _create(cov_client, headers, display_name="Owner Workspace")
    r = await cov_client.post(f"{BASE}/installations", headers=other_headers, json=_install())
    assert r.status_code == 409
    # the conflict never reveals which organisation owns the installation
    assert r.json()["detail"] == "Bot workspace is already connected to another organization"
    assert str(owner_org.id) not in r.text
    assert owner_org.name not in r.text
    assert first["id"] not in r.text
    assert "Owner Workspace" not in r.text
    # nothing was written for the second organisation; the owner's row is untouched
    listed = await cov_client.get(f"{BASE}/installations", headers=other_headers)
    assert listed.status_code == 200 and listed.json()["total"] == 0
    mine = await cov_client.get(f"{BASE}/installations", headers=headers)
    assert [item["id"] for item in mine.json()["items"]] == [first["id"]]
    assert mine.json()["items"][0]["display_name"] == "Owner Workspace"
