"""Saving access rules, and what the administrator pages say about them (docs/22)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from access_rule_support import (
    add_collection,
    add_document,
    add_member,
    add_org,
    add_rule,
    add_synced_document,
    allowed_actions_of,
    principal,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.db.session import get_db_session
from app.domains.permissions.services.conflict_detection_service import ConflictDetectionService
from app.domains.permissions.services.permissions_access_report_service import (
    PermissionsAccessFilters,
    PermissionsAccessReportService,
)
from app.main import app
from app.models.authorization import AuthorizationConflict

pytestmark = pytest.mark.asyncio

GRANTS = "/api/v1/admin/permissions/resource-grants"
DENIES = "/api/v1/admin/permissions/resource-denies"
NOW = datetime.now(tz=UTC)
HOUR = timedelta(hours=1)


@pytest_asyncio.fixture
async def world(db_session: AsyncSession) -> AsyncIterator[Any]:
    org = await add_org(db_session)
    admin = await add_member(db_session, org, "admin")
    user = await add_member(db_session, org)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[get_current_principal] = lambda: principal(org, admin, "admin")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        async def save(url: str, **values: Any) -> Any:
            body = {
                "principal_type": "user",
                "principal_value": str(user.id),
                "resource_type": "document",
                "action": "read_only",
                **values,
            }
            return await client.post(url, json=body)

        yield SimpleNamespace(org=org, admin=admin, user=user, client=client, save=save)
    app.dependency_overrides.clear()


async def test_a_saved_rule_applies_until_it_is_removed(
    db_session: AsyncSession, world: Any
) -> None:
    document = await add_document(db_session, world.org)
    me = principal(world.org, world.user)
    saved = await world.save(
        DENIES,
        principal_value=f" {world.user.email.upper()} ",
        resource_id=str(document.id).upper(),
        expires_at=(datetime.now() + timedelta(days=2)).isoformat(),
    )
    assert saved.status_code == 201
    rule = saved.json()
    assert rule["user_id"] == rule["principal_value"] == str(world.user.id)
    assert rule["principal_label"] == world.user.email and rule["applies"] is True
    assert rule["resource_id"] == str(document.id)
    assert await allowed_actions_of(db_session, world.org, me, document) == set()

    assert (await world.client.delete(f"{DENIES}/{rule['id']}")).status_code == 204
    assert "view" in await allowed_actions_of(db_session, world.org, me, document)
    listed = (await world.client.get(DENIES)).json()["items"][0]
    assert listed["status"] == "revoked" and listed["applies"] is False

    role = await world.save(GRANTS, principal_type="role", principal_value="Reviewer")
    assert role.json()["role_name"] == role.json()["principal_value"] == "reviewer"


async def test_rules_for_a_collection_or_a_source(db_session: AsyncSession, world: Any) -> None:
    collection = await add_collection(db_session, world.org)
    connection, _ = await add_synced_document(db_session, world.org, policy="open")
    for kind, resource in (("collection", collection), ("connector", connection)):
        saved = await world.save(DENIES, resource_type=kind, resource_id=str(resource.id))
        assert saved.status_code == 201


@pytest.mark.parametrize(
    ("url", "values", "code", "message"),
    [
        (GRANTS, {"principal_type": "team"}, 422, "no teams or groups"),
        (DENIES, {"principal_type": "group"}, 422, "no teams or groups"),
        (GRANTS, {"principal_type": "role", "principal_value": "Admin"}, 422, "full access"),
        (GRANTS, {"principal_type": "role", "principal_value": "boss"}, 422, "member, reviewer"),
        (GRANTS, {"principal_value": str(uuid4())}, 404, "No member"),
        (DENIES, {"principal_value": "nobody@example.com"}, 404, "No member"),
        (GRANTS, {"resource_type": "api_key"}, 422, "not possible"),
        (GRANTS, {"resource_type": "connector"}, 422, "not possible"),
        (DENIES, {"resource_type": "connector", "action": "sync"}, 422, "read_only"),
        (GRANTS, {"action": "evaluate"}, 422, "cite, export, manage, read_only, search"),
        (GRANTS, {"resource_id": "x"}, 404, "No document"),
        (GRANTS, {"resource_id": str(uuid4())}, 404, "No document"),
        (GRANTS, {"expires_at": "2020-01-01T00:00:00Z"}, 422, "past"),
    ],
)
async def test_a_rule_without_an_effect_is_refused(
    world: Any, url: str, values: dict[str, Any], code: int, message: str
) -> None:
    refused = await world.save(url, **values)
    assert refused.status_code == code
    assert message in refused.text
    assert (await world.client.get(url)).json()["total"] == 0


async def test_a_person_with_full_access_or_from_elsewhere_is_refused(
    db_session: AsyncSession, world: Any
) -> None:
    other = await add_org(db_session)
    stranger, foreign = await add_member(db_session, other), await add_document(db_session, other)
    assert (await world.save(DENIES, principal_value=str(world.admin.id))).status_code == 422
    assert (await world.save(DENIES, principal_value=stranger.email)).status_code == 404
    assert (await world.save(DENIES, resource_id=str(foreign.id))).status_code == 404


async def test_the_list_says_which_older_rules_apply(db_session: AsyncSession, world: Any) -> None:
    org = world.org
    expected = {}

    async def old(reason: str | None, **values: Any) -> None:
        rule = await add_rule(db_session, "deny", org, **{"who": world.user, **values})
        expected[str(rule.id)] = reason

    await old(None)
    await old(None, principal_value=world.user.email)
    await old(None, who="viewer")
    await old("full_access", who="owner")
    await old("full_access", who=world.admin)
    await old("role_not_found", who="custom one")
    await old("principal_not_supported", who="legal", principal_type="team")
    await old("person_not_found", principal_value="Some Name")
    await old("person_not_found", principal_value=str(uuid4()))
    await old("resource_not_supported", of="evaluation")
    await old("action_not_supported", action="sync")
    ended = await add_rule(db_session, "deny", org, who=world.user, expires_at=NOW - HOUR)
    later = await add_rule(db_session, "deny", org, who=world.user, expires_at=NOW + 9 * HOUR)
    expected[str(later.id)] = None

    active = (await world.client.get(f"{DENIES}?status=active")).json()["items"]
    assert {rule["id"]: rule["not_applied_reason"] for rule in active} == expected
    assert all(rule["applies"] is (rule["not_applied_reason"] is None) for rule in active)
    [past] = (await world.client.get(f"{DENIES}?status=expired")).json()["items"]
    assert past["id"] == str(ended.id)
    assert past["status"] == "expired" and past["applies"] is False
    assert (await world.client.get(f"{DENIES}?status=revoked")).json()["items"] == []


async def test_the_report_counts_only_rules_that_apply(
    db_session: AsyncSession, world: Any
) -> None:
    org, user = world.org, world.user
    document = await add_document(db_session, org)
    viewer = await add_member(db_session, org, "viewer")
    await add_rule(db_session, "allow", org, who=user, principal_value=user.email)
    await add_rule(db_session, "allow", org, who="viewer", action="cite")
    await add_rule(db_session, "allow", org, who="legal", principal_type="team")
    await add_rule(db_session, "allow", org, who=user, what=document, expires_at=NOW - HOUR)
    await add_rule(db_session, "deny", org, who=user, action="export")
    service = PermissionsAccessReportService()

    summary = await service.get_summary(db_session, organization_id=org.id)
    assert summary.broad_access_users == 2
    charts = await service.get_charts(db_session, organization_id=org.id)
    assert {row.user_id for row in charts.broad_access_users} == {str(user.id), str(viewer.id)}
    by_source = {row.access_source: row.count for row in charts.access_distribution}
    assert by_source["explicit_grant"] == 2
    rows = await service.list_rows(
        db_session, organization_id=org.id, filters=PermissionsAccessFilters()
    )
    assert {(row.user_email, row.role, row.access_level) for row in rows.items} == {
        (user.email, "member", "read_only"),
        (None, "viewer", "cite"),
        (user.email, "member", "denied: export"),
    }


async def test_conflicts_are_rules_that_cancel_each_other(
    db_session: AsyncSession, world: Any
) -> None:
    org, user = world.org, world.user
    document = await add_document(db_session, org)
    by_mail = await add_rule(
        db_session, "allow", org, who=user, what=document, principal_value=user.email
    )
    await add_rule(db_session, "allow", org, who="member", what=document)
    await add_rule(db_session, "allow", org, who="viewer", action="export")
    await add_rule(db_session, "allow", org, who="viewer", action="cite")
    await add_rule(db_session, "allow", org, who="x", principal_type="team")
    await add_rule(db_session, "deny", org, who=user)
    await add_rule(db_session, "deny", org, who="viewer", what=document, action="export")
    await add_rule(db_session, "deny", org, who="viewer", what=uuid4(), action="cite")
    await add_rule(db_session, "deny", org, who="member", expires_at=NOW - HOUR)

    await ConflictDetectionService().scan(db_session, org.id)
    found = (
        await db_session.scalars(
            select(AuthorizationConflict).where(
                AuthorizationConflict.conflict_type == "role_allow_resource_deny"
            )
        )
    ).all()
    assert [(conflict.grant_id, conflict.user_id) for conflict in found] == [(by_mail.id, user.id)]
