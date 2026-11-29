from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.bots.repositories.bots import BotRepository
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

repo = BotRepository()


async def _org_user(db: AsyncSession, *, active: bool = True) -> tuple[Organization, User]:
    org = Organization(name="BR", slug=f"br-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"br-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:6]}@br.test",
        is_active=active,
    )
    db.add(user)
    await db.flush()
    db.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.admin.value
        )
    )
    await db.flush()
    return org, user


async def _install(db: AsyncSession, org: Organization, user: User, *, workspace: str = "T1"):  # type: ignore[no-untyped-def]
    return await repo.create_installation(
        db,
        organization_id=org.id,
        provider="slack",
        external_workspace_id=workspace,
        external_tenant_id="",
        external_team_id="",
        display_name="Bot",
        status="enabled",
        default_source_scope={},
        config={"a": 1},
        installed_by_user_id=user.id,
    )


@pytest.mark.asyncio
async def test_installation_crud_and_org_isolation(db_session: AsyncSession) -> None:
    org, user = await _org_user(db_session)
    other_org, other_user = await _org_user(db_session)
    inst = await _install(db_session, org, user)
    await _install(db_session, org, user, workspace="T2")
    await _install(db_session, other_org, other_user, workspace="T9")

    listed = await repo.list_installations(db_session, organization_id=org.id)
    assert {i.external_workspace_id for i in listed} == {"T1", "T2"}

    assert (
        await repo.get_installation(db_session, installation_id=inst.id, organization_id=org.id)
    ) is not None
    assert (
        await repo.get_installation(
            db_session, installation_id=inst.id, organization_id=other_org.id
        )
    ) is None

    found = await repo.get_installation_by_external_scope(
        db_session, provider="slack", external_workspace_id="T1"
    )
    assert found is not None and found.id == inst.id
    assert (
        await repo.get_installation_by_external_scope(
            db_session, provider="teams", external_workspace_id="T1"
        )
    ) is None
    assert (
        await repo.get_installation_by_external_scope(
            db_session, provider="slack", external_workspace_id="T1", external_team_id="x"
        )
    ) is None


@pytest.mark.asyncio
async def test_update_installation_only_changes_given_fields(db_session: AsyncSession) -> None:
    org, user = await _org_user(db_session)
    inst = await _install(db_session, org, user)
    unchanged = await repo.update_installation(db_session, installation=inst)
    assert unchanged.display_name == "Bot" and unchanged.status == "enabled"

    updated = await repo.update_installation(
        db_session,
        installation=inst,
        display_name="Renamed",
        status="disabled",
        default_source_scope={"mode": "all"},
        config={"b": 2},
    )
    assert updated.display_name == "Renamed" and updated.status == "disabled"
    assert updated.default_source_scope_json == {"mode": "all"}
    assert updated.config_json == {"b": 2}


@pytest.mark.asyncio
async def test_user_mapping_upsert_and_isolation(db_session: AsyncSession) -> None:
    org, user = await _org_user(db_session)
    other_org, _ = await _org_user(db_session)
    _, second_user = await _org_user(db_session)
    inst = await _install(db_session, org, user)

    created = await repo.upsert_user_mapping(
        db_session,
        installation_id=inst.id,
        organization_id=org.id,
        external_user_id="U1",
        rudix_user_id=user.id,
        external_email="u1@x.test",
        status="active",
        created_by_user_id=user.id,
    )
    updated = await repo.upsert_user_mapping(
        db_session,
        installation_id=inst.id,
        organization_id=org.id,
        external_user_id="U1",
        rudix_user_id=second_user.id,
        external_email=None,
        status="disabled",
        created_by_user_id=None,
    )
    assert updated.id == created.id
    assert updated.rudix_user_id == second_user.id
    assert updated.external_email is None and updated.status == "disabled"

    listed = await repo.list_user_mappings(
        db_session, installation_id=inst.id, organization_id=org.id
    )
    assert [m.id for m in listed] == [created.id]
    assert (
        await repo.list_user_mappings(
            db_session, installation_id=inst.id, organization_id=other_org.id
        )
    ) == []
    assert (
        await repo.get_user_mapping(
            db_session,
            installation_id=inst.id,
            organization_id=other_org.id,
            external_user_id="U1",
        )
    ) is None


@pytest.mark.asyncio
async def test_active_mapped_user_requires_active_member_of_same_org(
    db_session: AsyncSession,
) -> None:
    org, user = await _org_user(db_session)
    inactive_org, inactive = await _org_user(db_session, active=False)
    inst = await _install(db_session, org, user)

    mapping = await repo.upsert_user_mapping(
        db_session,
        installation_id=inst.id,
        organization_id=org.id,
        external_user_id="U1",
        rudix_user_id=user.id,
        external_email=None,
        status="active",
        created_by_user_id=None,
    )
    result = await repo.get_active_mapped_user(db_session, organization_id=org.id, mapping=mapping)
    assert result is not None
    assert result[0].id == user.id and result[1] == [OrganizationRole.admin.value]

    # same mapping looked up as a different organization yields nothing
    assert (
        await repo.get_active_mapped_user(
            db_session, organization_id=inactive_org.id, mapping=mapping
        )
    ) is None

    mapping.rudix_user_id = inactive.id
    assert (
        await repo.get_active_mapped_user(
            db_session, organization_id=inactive_org.id, mapping=mapping
        )
    ) is None
