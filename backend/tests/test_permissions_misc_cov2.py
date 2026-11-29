"""Coverage round 2: permission repository filters, lockout guard and conflict lookup."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_conflict_detection_f335 import _seed_deny, _seed_grant, _seed_org

from app.domains.permissions.repositories.conflicts import ConflictsRepository
from app.domains.permissions.repositories.permissions import PermissionsRepository
from app.domains.permissions.services.permissions_service import check_role_permission_safety


def test_admin_cannot_remove_the_last_roles_manage_permission() -> None:
    current = {
        "owner": frozenset({"roles:view"}),
        "admin": frozenset({"roles:manage", "roles:view"}),
    }
    message = check_role_permission_safety("admin", ["roles:view"], all_roles_current=current)
    assert message is not None and "no privileged role (owner/admin)" in message
    # With another privileged role keeping the permission the same change is allowed.
    current["owner"] = frozenset({"roles:manage"})
    assert check_role_permission_safety("admin", ["roles:view"], all_roles_current=current) is None


@pytest.mark.asyncio
async def test_grant_and_deny_listings_filter_by_type_status_and_organization(
    db_session: AsyncSession,
) -> None:
    org, other = await _seed_org(db_session), await _seed_org(db_session)
    await _seed_grant(db_session, org_id=org.id, resource_type="document", resource_id="d1")
    inactive = await _seed_grant(
        db_session, org_id=org.id, resource_type="collection", resource_id="c1"
    )
    inactive.status = "revoked"
    await _seed_grant(db_session, org_id=other.id, resource_type="document", resource_id="x")
    await _seed_deny(
        db_session, org_id=org.id, principal_value="u1", resource_type="document", resource_id="d1"
    )
    revoked_deny = await _seed_deny(
        db_session, org_id=org.id, principal_value="u2", resource_type="connector", resource_id="k"
    )
    revoked_deny.status = "revoked"
    await db_session.flush()

    repo = PermissionsRepository()
    grants, total = await repo.list_grants(db_session, organization_id=org.id)
    assert total == 2 and {g.resource_id for g in grants} == {"d1", "c1"}
    grants, total = await repo.list_grants(
        db_session, organization_id=org.id, resource_type="collection"
    )
    assert total == 1 and grants[0].resource_id == "c1"
    grants, total = await repo.list_grants(db_session, organization_id=org.id, status="active")
    assert total == 1 and grants[0].resource_id == "d1"

    denies, total = await repo.list_denies(db_session, organization_id=org.id)
    assert total == 2
    denies, total = await repo.list_denies(
        db_session, organization_id=org.id, resource_type="connector"
    )
    assert total == 1 and denies[0].principal_value == "u2"
    denies, total = await repo.list_denies(db_session, organization_id=org.id, status="active")
    assert total == 1 and denies[0].principal_value == "u1"
    _, foreign_total = await repo.list_denies(db_session, organization_id=other.id)
    assert foreign_total == 0


@pytest.mark.asyncio
async def test_find_existing_open_conflict_matches_missing_resource_id(
    db_session: AsyncSession,
) -> None:
    org = await _seed_org(db_session)
    repo = ConflictsRepository()
    created = await repo.create_conflict(
        db_session,
        organization_id=org.id,
        subject_type="user",
        subject_value="u-1",
        user_id=None,
        role_name=None,
        resource_type="document",
        resource_id=None,
        action="read_only",
        conflict_type="role_allow_resource_deny",
        severity_db="high",
        conflict_summary="wildcard",
    )
    lookup = {
        "organization_id": org.id,
        "subject_value": "u-1",
        "resource_type": "document",
        "action": "read_only",
        "conflict_type": "role_allow_resource_deny",
    }
    found = await repo.find_existing_open_conflict(db_session, resource_id=None, **lookup)
    assert found is not None and found.id == created.id
    assert await repo.find_existing_open_conflict(db_session, resource_id="doc-1", **lookup) is None
