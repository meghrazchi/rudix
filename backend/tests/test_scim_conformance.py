"""SCIM 2.0 conformance for the Users endpoints and discovery (R09-10, 0.9.0).

Covers lookup by Rudix id (with the ``externalId`` fallback), the filter grammar, pagination,
RFC 7644 PATCH forms (Okta and Microsoft Entra ID styles), the SCIM error schema for every
error, discovery endpoints, session revocation on deprovisioning, and organisation isolation.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.core.config import AuthProvider, settings
from app.core.metrics import registry
from app.db.session import get_db_session
from app.db.tenant_context import bind_session_tenant
from app.domains.scim.services.scim_patch import (
    ScimPatchError,
    ScimUserChanges,
    compose_display_name,
    interpret_patch,
    parse_bool,
)
from app.domains.scim.services.scim_service import _hash_token
from app.main import app
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.mfa_support import seed_session_row

pytestmark = pytest.mark.asyncio
SCIM = "/api/v1/scim/v2"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"


@pytest_asyncio.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret-scim-conformance"),
        "app_auth_issuer": "rudix-test",
        "app_auth_audience": "rudix-test-audience",
        "rate_limit_enabled": False,
        "metrics_enabled": True,
    }.items():
        monkeypatch.setattr(settings, name, value)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncIterator[AsyncSession]:
        db_session.info.pop("enforce_tenant_guard", None)
        bind_session_tenant(db_session, None)
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def _org_with_token(db_session: AsyncSession) -> tuple[Organization, dict[str, str]]:
    org = Organization(name=f"SCIM {uuid4().hex[:6]}", slug=f"scim-c-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    raw = secrets.token_hex(32)
    db_session.add(
        OrgSCIMConfig(
            organization_id=org.id, enabled=True, token_hash=_hash_token(raw), token_hint=raw[-4:]
        )
    )
    await db_session.commit()
    return org, {"Authorization": f"Bearer {raw}"}


async def _create(
    client: AsyncClient, auth: dict[str, str], user_name: str, **extra: Any
) -> dict[str, Any]:
    payload = {"schemas": [USER_SCHEMA], "userName": user_name, "active": True, **extra}
    response = await client.post(f"{SCIM}/Users", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    assert response.headers["content-type"].startswith("application/scim+json")
    body: dict[str, Any] = response.json()
    return body


async def _patch(
    client: AsyncClient, auth: dict[str, str], user_id: str, operations: list[Any]
) -> Response:
    return await client.patch(
        f"{SCIM}/Users/{user_id}",
        headers=auth,
        json={"schemas": [PATCH_SCHEMA], "Operations": operations},
    )


def _assert_scim_error(
    response: Response, status_code: int, scim_type: str | None = None
) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    assert response.headers["content-type"].startswith("application/scim+json")
    body: dict[str, Any] = response.json()
    assert body["schemas"] == [ERROR_SCHEMA]
    assert body["status"] == str(status_code)
    assert body["detail"]
    if scim_type is None:
        assert "scimType" not in body
    else:
        assert body["scimType"] == scim_type
    return body


def _email() -> str:
    return f"scim-{uuid4().hex[:8]}@corp.example"


# ── Lookup by id ──────────────────────────────────────────────────────────────


async def test_users_are_addressed_by_rudix_id_and_external_id(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email(), externalId="ext-001")
    user_id = created["id"]
    assert UUID(user_id)
    assert created["meta"]["location"].endswith(f"/Users/{user_id}")
    by_id = await client.get(f"{SCIM}/Users/{user_id}", headers=auth)
    assert by_id.status_code == 200 and by_id.json()["externalId"] == "ext-001"
    by_external = await client.get(f"{SCIM}/Users/ext-001", headers=auth)
    assert by_external.json()["id"] == user_id
    replaced = await client.put(
        f"{SCIM}/Users/{user_id}",
        headers=auth,
        json={
            "schemas": [USER_SCHEMA],
            "userName": created["userName"],
            "name": {"givenName": "Grace", "familyName": "Hopper"},
            "active": True,
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["displayName"] == "Grace Hopper"
    deleted = await client.delete(f"{SCIM}/Users/{user_id}", headers=auth)
    assert deleted.status_code == 204
    _assert_scim_error(await client.get(f"{SCIM}/Users/{user_id}", headers=auth), 404)


async def test_create_links_an_existing_user_of_the_organisation(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, auth = await _org_with_token(db_session)
    email = _email()
    existing = User(organization_id=org.id, external_auth_id=f"x-{uuid4().hex}", email=email)
    db_session.add(existing)
    await db_session.commit()
    created = await _create(client, auth, email, externalId="link-1", displayName="Linked")
    assert created["id"] == str(existing.id)
    membership = await db_session.execute(
        select(OrganizationMember).where(OrganizationMember.user_id == existing.id)
    )
    assert membership.scalar_one().organization_id == org.id


async def test_scim_json_request_bodies_are_accepted(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, auth = await _org_with_token(db_session)
    payload = {"schemas": [USER_SCHEMA], "userName": _email(), "active": "True"}
    response = await client.post(
        f"{SCIM}/Users",
        headers={**auth, "content-type": "application/scim+json"},
        content=json.dumps(payload),
    )
    assert response.status_code == 201, response.text
    assert response.json()["active"] is True


async def test_emails_list_prefers_the_work_address(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, auth = await _org_with_token(db_session)
    work = _email()
    created = await _create(
        client,
        auth,
        "login-name@corp.example",
        emails=[
            {"value": _email(), "type": "home", "primary": True},
            {"value": work, "type": "work", "primary": False},
        ],
    )
    assert created["userName"] == work


# ── Filters and pagination ────────────────────────────────────────────────────


async def _list(client: AsyncClient, auth: dict[str, str], **params: Any) -> Response:
    return await client.get(f"{SCIM}/Users", headers=auth, params=params)


@pytest.mark.parametrize(
    "template",
    [
        'userName eq "{email}"',
        'USERNAME EQ "{email}"',
        'urn:ietf:params:scim:schemas:core:2.0:User:userName eq "{email}"',
        'externalId eq "{external}"',
        'emails.value eq "{email}"',
        'emails[type eq "work"].value eq "{email}"',
    ],
)
async def test_each_supported_filter_matches_one_user(
    client: AsyncClient, db_session: AsyncSession, template: str
) -> None:
    _, auth = await _org_with_token(db_session)
    email = _email()
    await _create(client, auth, email, externalId="filter-ext")
    await _create(client, auth, _email(), externalId="other-ext")
    expression = template.format(
        email=email.upper() if "USERNAME" in template else email, external="filter-ext"
    )
    response = await _list(client, auth, filter=expression)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totalResults"] == 1
    assert body["itemsPerPage"] == 1
    assert body["Resources"][0]["userName"] == email


@pytest.mark.parametrize(
    "expression",
    [
        'displayName eq "x"',
        'userName co "corp"',
        'userName eq "a" and active eq true',
        'emails[type eq "home"].value eq "a@b.c"',
        "userName eq unquoted",
        "x" * 2000,
    ],
)
async def test_unsupported_filters_answer_invalid_filter(
    client: AsyncClient, db_session: AsyncSession, expression: str
) -> None:
    _, auth = await _org_with_token(db_session)
    await _create(client, auth, _email())
    _assert_scim_error(await _list(client, auth, filter=expression), 400, "invalidFilter")


async def test_pagination_reports_totals_and_caps_count(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, auth = await _org_with_token(db_session)
    for _ in range(3):
        await _create(client, auth, _email())
    page = (await _list(client, auth, startIndex=2, count=1)).json()
    assert (page["totalResults"], page["startIndex"], page["itemsPerPage"]) == (3, 2, 1)
    clamped = (await _list(client, auth, startIndex=0, count=1000)).json()
    assert (clamped["startIndex"], clamped["itemsPerPage"]) == (1, 3)
    empty = (await _list(client, auth, count=0)).json()
    assert (empty["totalResults"], empty["itemsPerPage"], empty["Resources"]) == (3, 0, [])
    beyond = (await _list(client, auth, startIndex=10)).json()
    assert (beyond["totalResults"], beyond["itemsPerPage"]) == (3, 0)


# ── PATCH ─────────────────────────────────────────────────────────────────────


async def test_entra_style_string_booleans_and_paths(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email(), displayName="Ada Lovelace")
    new_email = _email()
    response = await _patch(
        client,
        auth,
        created["id"],
        [
            {"op": "Replace", "path": "active", "value": "False"},
            {"op": "Replace", "path": "name.givenName", "value": "Augusta"},
            {"op": "Add", "path": 'emails[type eq "work"].value', "value": new_email},
            {"op": "Replace", "path": "externalId", "value": "entra-object-id"},
            {"op": "Add", "path": "title", "value": "Engineer"},
            {
                "op": "Add",
                "path": "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:department",
                "value": "R&D",
            },
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["active"] is False
    assert body["displayName"] == "Augusta Lovelace"
    assert body["userName"] == new_email
    assert body["externalId"] == "entra-object-id"
    reactivated = await _patch(
        client, auth, created["id"], [{"op": "replace", "path": "active", "value": "True"}]
    )
    assert reactivated.json()["active"] is True


async def test_okta_style_patch_without_path(client: AsyncClient, db_session: AsyncSession) -> None:
    _, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email())
    response = await _patch(
        client,
        auth,
        created["id"],
        [
            {
                "op": "replace",
                "value": {
                    "active": False,
                    "displayName": "Okta Name",
                    "name": {"givenName": "Ignored", "familyName": "Ignored"},
                    "schemas": [USER_SCHEMA],
                },
            }
        ],
    )
    assert response.status_code == 200, response.text
    assert response.json()["active"] is False
    assert response.json()["displayName"] == "Okta Name"


async def test_patch_remove_and_username(client: AsyncClient, db_session: AsyncSession) -> None:
    _, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email(), displayName="Someone", externalId="ext-r")
    renamed = _email()
    response = await _patch(
        client,
        auth,
        created["id"],
        [
            {"op": "remove", "path": "displayName"},
            {"op": "remove", "path": "externalId"},
            {"op": "replace", "path": "userName", "value": renamed},
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["displayName"] is None
    assert body["externalId"] is None
    assert body["userName"] == renamed


@pytest.mark.parametrize(
    ("operations", "scim_type"),
    [
        ([{"op": "replace", "path": "nickname2", "value": "x"}], "invalidPath"),
        (
            [{"op": "replace", "path": 'emails[type eq "home"].value', "value": "a@b.c"}],
            "invalidPath",
        ),
        ([{"op": "replace", "value": {"favouriteColour": "blue"}}], "invalidPath"),
        ([{"op": "remove", "path": "active"}], "mutability"),
        ([{"op": "remove"}], "noTarget"),
        ([{"op": "move", "path": "active", "value": True}], "invalidSyntax"),
        ([{"op": "replace", "path": "active", "value": "maybe"}], "invalidValue"),
        ([{"op": "replace", "value": "not-an-object"}], "invalidValue"),
        ([], "invalidSyntax"),
        ([{"op": "replace", "path": "userName", "value": "no-at-sign"}], "invalidValue"),
    ],
)
async def test_invalid_patches_answer_scim_errors(
    client: AsyncClient,
    db_session: AsyncSession,
    operations: list[Any],
    scim_type: str,
) -> None:
    _, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email())
    _assert_scim_error(await _patch(client, auth, created["id"], operations), 400, scim_type)


async def test_patch_interpreter_edge_cases() -> None:
    assert parse_bool(True) is True and parse_bool(" false ") is False
    with pytest.raises(ScimPatchError):
        parse_bool(1)
    with pytest.raises(ScimPatchError) as excinfo:
        interpret_patch(["not-an-object"])
    assert excinfo.value.scim_type == "invalidSyntax"
    with pytest.raises(ScimPatchError) as excinfo:
        interpret_patch([{"op": "add", "path": 5, "value": 1}])
    assert excinfo.value.scim_type == "invalidPath"
    with pytest.raises(ScimPatchError):
        interpret_patch([{"op": "add", "path": "displayName", "value": {"x": 1}}])
    with pytest.raises(ScimPatchError):
        interpret_patch([{"op": "add", "path": "name", "value": "x"}])
    for bad in ([], [{"x": 1}], ["x"], "x@corp.example"):
        if isinstance(bad, str):
            assert interpret_patch([{"op": "add", "path": "emails", "value": bad}]).email == bad
            continue
        with pytest.raises(ScimPatchError):
            interpret_patch([{"op": "add", "path": "emails", "value": bad}])
    primary = interpret_patch(
        [
            {
                "op": "add",
                "path": "emails",
                "value": [{"value": "a@x.example"}, {"value": "b@x.example", "primary": True}],
            }
        ]
    )
    assert primary.email == "b@x.example"
    first = interpret_patch([{"op": "add", "path": "emails", "value": [{"value": "c@x.example"}]}])
    assert first.email == "c@x.example"
    numeric = interpret_patch([{"op": "add", "path": "displayName", "value": 42}])
    assert numeric.display_name == "42"
    ignored = interpret_patch(
        [{"op": "add", "path": 'phoneNumbers[type eq "work"].value', "value": "1"}]
    )
    assert ignored.ignored
    assert compose_display_name("Ada Lovelace", ScimUserChanges()) == (False, "Ada Lovelace")
    family_only = interpret_patch([{"op": "add", "path": "name.familyName", "value": "Byron"}])
    assert compose_display_name("Ada Lovelace", family_only) == (True, "Ada Byron")
    assert compose_display_name(None, family_only) == (True, "Byron")


# ── Errors ────────────────────────────────────────────────────────────────────


async def test_authentication_errors_use_the_scim_schema(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    before = registry.get_sample_value(
        "rudix_scim_requests_total", {"operation": "auth", "result": "unauthorized"}
    )
    missing = await client.get(f"{SCIM}/Users")
    _assert_scim_error(missing, 401)
    assert missing.headers["www-authenticate"] == "Bearer"
    _assert_scim_error(
        await client.get(f"{SCIM}/Users", headers={"Authorization": "Bearer wrong"}), 401
    )
    _assert_scim_error(
        await client.get(f"{SCIM}/Users", headers={"Authorization": "Basic abc"}), 401
    )
    after = registry.get_sample_value(
        "rudix_scim_requests_total", {"operation": "auth", "result": "unauthorized"}
    )
    assert (after or 0) - (before or 0) == 3


async def test_not_found_conflict_and_invalid_body_use_the_scim_schema(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, other_auth = await _org_with_token(db_session)
    _, auth = await _org_with_token(db_session)
    taken = await _create(client, other_auth, _email())
    for method in ("get", "delete"):
        _assert_scim_error(
            await getattr(client, method)(f"{SCIM}/Users/{uuid4()}", headers=auth), 404
        )
    _assert_scim_error(
        await _patch(client, auth, "missing", [{"op": "replace", "path": "active", "value": True}]),
        404,
    )
    conflict = await client.post(
        f"{SCIM}/Users",
        headers=auth,
        json={"schemas": [USER_SCHEMA], "userName": taken["userName"]},
    )
    body = _assert_scim_error(conflict, 409, "uniqueness")
    assert "IntegrityError" not in body["detail"]
    mine = await _create(client, auth, _email())
    _assert_scim_error(
        await _patch(
            client,
            auth,
            mine["id"],
            [{"op": "replace", "path": "userName", "value": taken["userName"]}],
        ),
        409,
        "uniqueness",
    )
    _assert_scim_error(
        await client.put(
            f"{SCIM}/Users/{mine['id']}",
            headers=auth,
            json={"schemas": [USER_SCHEMA], "userName": taken["userName"]},
        ),
        409,
        "uniqueness",
    )
    _assert_scim_error(
        await client.post(f"{SCIM}/Users", headers=auth, json={"schemas": [USER_SCHEMA]}),
        400,
        "invalidSyntax",
    )
    _assert_scim_error(
        await client.post(f"{SCIM}/Users", headers=auth, json={"userName": "no-at-sign"}),
        400,
        "invalidValue",
    )


# ── Discovery ─────────────────────────────────────────────────────────────────


async def test_discovery_endpoints_describe_the_user_resource(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    config = (await client.get(f"{SCIM}/ServiceProviderConfig")).json()
    assert config["patch"]["supported"] is True
    assert config["bulk"]["supported"] is False
    assert config["filter"] == {"supported": True, "maxResults": 200}
    assert config["meta"]["resourceType"] == "ServiceProviderConfig"

    types = await client.get(f"{SCIM}/ResourceTypes")
    assert types.headers["content-type"].startswith("application/scim+json")
    assert [r["id"] for r in types.json()["Resources"]] == ["User"]
    assert (await client.get(f"{SCIM}/ResourceTypes/User")).json()["endpoint"] == "/Users"
    _assert_scim_error(await client.get(f"{SCIM}/ResourceTypes/Group"), 404)

    schemas = (await client.get(f"{SCIM}/Schemas")).json()
    assert schemas["totalResults"] == 1
    names = {a["name"] for a in schemas["Resources"][0]["attributes"]}
    assert {"userName", "active", "emails", "externalId", "name", "displayName"} <= names
    assert (await client.get(f"{SCIM}/Schemas/{USER_SCHEMA}")).json()["id"] == USER_SCHEMA
    _assert_scim_error(await client.get(f"{SCIM}/Schemas/unknown"), 404)


async def test_groups_answer_a_scim_404(client: AsyncClient, db_session: AsyncSession) -> None:
    _, auth = await _org_with_token(db_session)
    _assert_scim_error(await client.get(f"{SCIM}/Groups", headers=auth), 404)
    _assert_scim_error(await client.get(f"{SCIM}/Groups/abc", headers=auth), 404)
    _assert_scim_error(await client.get(f"{SCIM}/Groups"), 401)


# ── Deprovisioning and sessions ───────────────────────────────────────────────


async def _user(db_session: AsyncSession, user_id: str) -> User:
    user = await db_session.get(User, UUID(user_id))
    assert user is not None
    await db_session.refresh(user)
    return user


async def _sessions(db_session: AsyncSession, user_id: UUID) -> list[AuthRefreshSession]:
    result = await db_session.execute(
        select(AuthRefreshSession).where(AuthRefreshSession.user_id == user_id)
    )
    rows = list(result.scalars().all())
    for row in rows:
        await db_session.refresh(row)
    return rows


@pytest.mark.parametrize("how", ["delete", "patch", "put"])
async def test_deactivation_revokes_sessions_and_blocks_refresh(
    client: AsyncClient, db_session: AsyncSession, how: str
) -> None:
    org, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email())
    user = await _user(db_session, created["id"])
    _, refresh = await seed_session_row(db_session, user, org.id)

    if how == "delete":
        response = await client.delete(f"{SCIM}/Users/{created['id']}", headers=auth)
        assert response.status_code == 204
    elif how == "patch":
        response = await _patch(
            client, auth, created["id"], [{"op": "replace", "path": "active", "value": "False"}]
        )
        assert response.status_code == 200
    else:
        response = await client.put(
            f"{SCIM}/Users/{created['id']}",
            headers=auth,
            json={"schemas": [USER_SCHEMA], "userName": created["userName"], "active": False},
        )
        assert response.status_code == 200

    rows = await _sessions(db_session, user.id)
    assert rows and all(r.revoked_reason == "scim_deprovisioned" for r in rows)
    client.cookies.clear()
    refreshed = await client.post("/api/v1/auth/token/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 401


async def test_refresh_rejects_an_inactive_user_and_revokes_sessions(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, auth = await _org_with_token(db_session)
    created = await _create(client, auth, _email())
    user = await _user(db_session, created["id"])
    _, refresh = await seed_session_row(db_session, user, org.id)
    user.is_active = False
    await db_session.commit()
    client.cookies.clear()
    refreshed = await client.post("/api/v1/auth/token/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 401
    rows = await _sessions(db_session, user.id)
    assert [r.revoked_reason for r in rows] == ["user_inactive"]


# ── Organisation isolation ────────────────────────────────────────────────────


async def test_token_of_one_organisation_never_reaches_another(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, auth_a = await _org_with_token(db_session)
    org_b, auth_b = await _org_with_token(db_session)
    victim = await _create(client, auth_b, _email(), externalId="shared-ext")
    await _create(client, auth_a, _email(), externalId="shared-ext-a")
    for path in (victim["id"], "shared-ext"):
        _assert_scim_error(await client.get(f"{SCIM}/Users/{path}", headers=auth_a), 404)
    _assert_scim_error(
        await _patch(
            client, auth_a, victim["id"], [{"op": "replace", "path": "active", "value": False}]
        ),
        404,
    )
    _assert_scim_error(
        await client.put(
            f"{SCIM}/Users/{victim['id']}",
            headers=auth_a,
            json={"schemas": [USER_SCHEMA], "userName": victim["userName"], "active": False},
        ),
        404,
    )
    _assert_scim_error(await client.delete(f"{SCIM}/Users/{victim['id']}", headers=auth_a), 404)
    listed = (await _list(client, auth_a, filter=f'userName eq "{victim["userName"]}"')).json()
    assert listed["totalResults"] == 0
    still = await _user(db_session, victim["id"])
    assert still.is_active is True

    # A member of A whose home organisation is B is not A's SCIM user either.
    org_a_member = await db_session.execute(
        select(OrgSCIMConfig.organization_id).where(OrgSCIMConfig.organization_id != org_b.id)
    )
    org_a_id = org_a_member.scalars().first()
    db_session.add(
        OrganizationMember(
            organization_id=org_a_id, user_id=still.id, role=OrganizationRole.member.value
        )
    )
    await db_session.commit()
    _assert_scim_error(await client.get(f"{SCIM}/Users/{victim['id']}", headers=auth_a), 404)
