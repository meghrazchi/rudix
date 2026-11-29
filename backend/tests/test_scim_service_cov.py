from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.scim.services.scim_filters import ScimFilter
from app.domains.scim.services.scim_service import SCIMService, _hash_token
from app.models.enums import OrganizationRole
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

svc = SCIMService()


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="S", slug=f"s-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def _config(db: AsyncSession, org: Organization) -> OrgSCIMConfig:
    config, _ = await svc.enable(db, organization_id=org.id, actor_id=None)
    return config


@pytest.mark.asyncio
async def test_enable_creates_hashed_token_then_reissues(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    config, raw = await svc.enable(db_session, organization_id=str(org.id), actor_id=None)
    assert len(raw) == 64
    assert config.token_hash == _hash_token(raw) and config.token_hash != raw
    assert config.token_hint == raw[-4:] and config.enabled is True

    again, raw2 = await svc.enable(db_session, organization_id=org.id, actor_id=None)
    assert again.id == config.id and raw2 != raw
    assert again.token_hash == _hash_token(raw2)
    # old token no longer resolves, the new one does
    assert await svc.get_config_by_token_hash(db_session, token_hash=_hash_token(raw)) is None
    found = await svc.get_config_by_token_hash(db_session, token_hash=_hash_token(raw2))
    assert found is not None and found.id == config.id


@pytest.mark.asyncio
async def test_rotate_disable_and_disabled_tokens(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    with pytest.raises(ValueError, match="not configured"):
        await svc.rotate_token(db_session, organization_id=org.id, actor_id=None)
    assert await svc.disable(db_session, organization_id=org.id) is False

    config, raw = await svc.enable(db_session, organization_id=org.id, actor_id=None)
    rotated, new_raw = await svc.rotate_token(db_session, organization_id=org.id, actor_id=None)
    assert rotated.token_hash == _hash_token(new_raw) != _hash_token(raw)

    config.enabled = False
    await db_session.flush()
    assert await svc.get_config_by_token_hash(db_session, token_hash=_hash_token(new_raw)) is None
    assert await svc.disable(db_session, organization_id=org.id) is True
    assert await svc.get_config(db_session, organization_id=org.id) is None


@pytest.mark.asyncio
async def test_provision_creates_user_member_and_counts(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    config = await _config(db_session, org)
    user = await svc.provision_user(
        db_session,
        organization_id=org.id,
        scim_external_id="ext-1",
        email="  New.User@Example.COM ",
        display_name="New User",
        is_active=True,
        config=config,
    )
    assert user.email == "new.user@example.com"
    assert user.provisioned_by == "scim" and user.scim_external_id == "ext-1"
    # the auth subject is an opaque per-org id, not the IdP-controlled externalId
    assert user.external_auth_id.startswith(f"scim:{org.id}:")
    assert "ext-1" not in user.external_auth_id
    assert config.provisioned_count == 1 and config.last_sync_at is not None
    member = (
        await db_session.execute(
            select(OrganizationMember).where(OrganizationMember.user_id == user.id)
        )
    ).scalar_one()
    assert member.role == OrganizationRole.member.value

    by_scim = await svc.get_user_by_scim_id(
        db_session, scim_external_id="ext-1", organization_id=org.id
    )
    assert by_scim is not None and by_scim.id == user.id
    # the SCIM ``id`` is the Rudix user id; older links resolved by externalId still work
    by_id = await svc.get_user(db_session, scim_id=str(user.id), organization_id=org.id)
    assert by_id is not None and by_id.id == user.id
    legacy = await svc.get_user(db_session, scim_id="ext-1", organization_id=org.id)
    assert legacy is not None and legacy.id == user.id
    other_org = await _org(db_session)
    assert (
        await svc.get_user(db_session, scim_id=str(user.id), organization_id=other_org.id) is None
    )
    by_email = await svc.get_user_by_email(
        db_session, email="NEW.user@example.com", organization_id=str(org.id)
    )
    assert by_email is not None and by_email.id == user.id


@pytest.mark.asyncio
async def test_provision_existing_email_links_instead_of_duplicating(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    config = await _config(db_session, org)
    existing = User(
        organization_id=org.id,
        external_auth_id="manual",
        email="dup@example.com",
        display_name="Old",
    )
    db_session.add(existing)
    await db_session.flush()

    linked = await svc.provision_user(
        db_session,
        organization_id=org.id,
        scim_external_id="ext-dup",
        email="DUP@example.com",
        display_name="",
        is_active=False,
        config=config,
    )
    assert linked.id == existing.id
    assert linked.scim_external_id == "ext-dup" and linked.provisioned_by == "scim"
    assert linked.is_active is False
    assert linked.display_name == "Old"  # empty display name does not overwrite
    assert (config.provisioned_count or 0) == 0


@pytest.mark.asyncio
async def test_update_and_deprovision_adjust_counters_and_membership(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    config = await _config(db_session, org)
    user = await svc.provision_user(
        db_session,
        organization_id=org.id,
        scim_external_id="e",
        email="u@example.com",
        display_name="U",
        is_active=True,
        config=config,
    )
    await svc.update_user(db_session, user=user, display_name="U2", is_active=False, config=config)
    assert user.display_name == "U2" and user.is_active is False
    assert config.deprovisioned_count == 1
    await svc.update_user(db_session, user=user, display_name="U3", is_active=True, config=config)
    assert config.provisioned_count == 2
    await svc.update_user(db_session, user=user, display_name="U4", is_active=True, config=config)
    assert config.provisioned_count == 2 and config.deprovisioned_count == 1

    await svc.deprovision_user(db_session, user=user, config=config)
    assert user.is_active is False and config.deprovisioned_count == 2
    members = (
        (
            await db_session.execute(
                select(OrganizationMember).where(OrganizationMember.user_id == user.id)
            )
        )
        .scalars()
        .all()
    )
    assert members == []
    # second deprovision (no membership left) still succeeds and counts
    await svc.deprovision_user(db_session, user=user, config=config)
    assert config.deprovisioned_count == 3


@pytest.mark.asyncio
async def test_list_users_is_org_scoped_filtered_and_paginated(db_session: AsyncSession) -> None:
    org_a, org_b = await _org(db_session), await _org(db_session)

    async def _member(org: Organization, name: str, *, member: bool = True) -> User:
        user = User(
            organization_id=org.id,
            external_auth_id=name,
            email=f"{name}@x.test",
            scim_external_id=f"ext-{name}",
        )
        db_session.add(user)
        await db_session.flush()
        if member:
            db_session.add(
                OrganizationMember(
                    organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
                )
            )
            await db_session.flush()
        return user

    for i in range(3):
        await _member(org_a, f"a{i}")
    await _member(org_a, "a-left", member=False)  # no membership: not listed
    await _member(org_b, "b0")

    users, total = await svc.list_users(db_session, organization_id=org_a.id)
    assert total == 3 and {u.email for u in users} == {"a0@x.test", "a1@x.test", "a2@x.test"}
    users, total = await svc.list_users(
        db_session, organization_id=org_a.id, count=1, start_index=2
    )
    assert total == 3 and len(users) == 1
    users, total = await svc.list_users(db_session, organization_id=org_a.id, count=0)
    assert users == [] and total == 3
    # ``total`` counts the filter's matches, not the whole organization
    users, total = await svc.list_users(
        db_session, organization_id=org_a.id, filter_email="  A1@x.test "
    )
    assert [u.email for u in users] == ["a1@x.test"] and total == 1
    users, total = await svc.list_users(
        db_session,
        organization_id=org_a.id,
        scim_filter=ScimFilter(attribute="externalId", value="ext-a2"),
    )
    assert [u.email for u in users] == ["a2@x.test"] and total == 1
    users, total = await svc.list_users(
        db_session, organization_id=org_a.id, filter_email="b0@x.test"
    )
    assert users == [] and total == 0


def test_authenticate_scim_request_header_parsing() -> None:
    assert svc.authenticate_scim_request(None) is None
    assert svc.authenticate_scim_request("") is None
    assert svc.authenticate_scim_request("Basic abc") is None
    assert svc.authenticate_scim_request("Bearer") is None
    assert svc.authenticate_scim_request("Bearer    ") is None
    assert svc.authenticate_scim_request(" bearer tok ") == _hash_token("tok")
