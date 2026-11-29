from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.memory.repositories.memory import (
    OrgWorkflowRepository,
    UserMemoryPreferenceRepository,
)
from app.models.org_memory import OrgWorkflow
from app.models.organization import Organization
from app.models.user import User

wf_repo = OrgWorkflowRepository()
pref_repo = UserMemoryPreferenceRepository()


async def seed_org(db: AsyncSession) -> tuple[Organization, User]:
    org = Organization(name="Mem", slug=f"mem-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex}",
        email=f"{uuid4().hex}@example.com",
    )
    db.add(user)
    await db.flush()
    return org, user


async def make(
    db: AsyncSession,
    org: Organization,
    name: str,
    wf_type: str = "onboarding_faq",
    desc: str | None = None,
) -> OrgWorkflow:
    return await wf_repo.create(
        db,
        organization_id=org.id,
        created_by_id=None,
        name=name,
        description=desc,
        workflow_type=wf_type,
        steps_json=None,
        role_scope_csv=None,
        collection_scope_ids_json=None,
        verified_knowledge_card_id=None,
    )


@pytest.mark.asyncio
async def test_workflow_listing_filters_and_counts(db_session: AsyncSession) -> None:
    org, _ = await seed_org(db_session)
    other, _ = await seed_org(db_session)
    onboarding = await make(db_session, org, "Onboarding", "onboarding_faq", "welcome new hires")
    await make(db_session, org, "Expenses", "contract_review", "claim receipts")
    archived = await make(db_session, org, "Old onboarding", "onboarding_faq")
    await wf_repo.archive(db_session, archived)
    await make(db_session, other, "Other org onboarding")
    await wf_repo.increment_use_count(db_session, onboarding)
    await wf_repo.increment_use_count(db_session, onboarding)
    assert onboarding.use_count == 2

    active = await wf_repo.list_active(db_session, organization_id=org.id)
    assert [w.name for w in active] == ["Onboarding", "Expenses"]
    only_sop = await wf_repo.list_active(
        db_session, organization_id=org.id, workflow_type="onboarding_faq"
    )
    assert [w.name for w in only_sop] == ["Onboarding"]
    by_desc = await wf_repo.list_active(db_session, organization_id=org.id, query="RECEIPTS")
    assert [w.name for w in by_desc] == ["Expenses"]
    paged = await wf_repo.list_active(db_session, organization_id=org.id, limit=1, offset=1)
    assert [w.name for w in paged] == ["Expenses"]

    everything = await wf_repo.list_all_admin(db_session, organization_id=org.id)
    assert {w.name for w in everything} == {"Onboarding", "Expenses", "Old onboarding"}
    archived_only = await wf_repo.list_all_admin(
        db_session, organization_id=org.id, status="archived"
    )
    assert [w.name for w in archived_only] == ["Old onboarding"]
    typed = await wf_repo.list_all_admin(
        db_session, organization_id=org.id, workflow_type="contract_review"
    )
    assert [w.name for w in typed] == ["Expenses"]
    searched = await wf_repo.list_all_admin(db_session, organization_id=org.id, query="onboard")
    assert {w.name for w in searched} == {"Onboarding", "Old onboarding"}

    assert await wf_repo.count_active(db_session, organization_id=org.id) == 2
    assert (
        await wf_repo.count_active(
            db_session, organization_id=org.id, workflow_type="onboarding_faq"
        )
        == 1
    )
    assert await wf_repo.count_active(db_session, organization_id=org.id, query="onboard") == 1
    assert await wf_repo.count_all_admin(db_session, organization_id=org.id) == 3
    assert await wf_repo.count_all_admin(db_session, organization_id=org.id, status="archived") == 1
    assert (
        await wf_repo.count_all_admin(
            db_session, organization_id=org.id, workflow_type="onboarding_faq"
        )
        == 2
    )
    assert await wf_repo.count_all_admin(db_session, organization_id=org.id, query="exp") == 1


@pytest.mark.asyncio
async def test_workflow_get_update_delete_are_org_scoped(db_session: AsyncSession) -> None:
    org, _ = await seed_org(db_session)
    wf = await make(db_session, org, "Flow")
    assert (await wf_repo.get(db_session, workflow_id=wf.id, organization_id=org.id)) is not None
    assert await wf_repo.get(db_session, workflow_id=wf.id, organization_id=uuid4()) is None

    card = uuid4()
    await wf_repo.update(
        db_session,
        wf,
        name="Renamed",
        description="d",
        workflow_type="policy_comparison",
        steps_json='["a"]',
        role_scope_csv="admin",
        collection_scope_ids_json='["c"]',
        verified_knowledge_card_id=card,
    )
    assert (wf.name, wf.description, wf.workflow_type) == ("Renamed", "d", "policy_comparison")
    assert (wf.steps, wf.role_scope, wf.collection_scope_ids) == ('["a"]', "admin", '["c"]')
    assert wf.verified_knowledge_card_id == card

    await wf_repo.update(
        db_session,
        wf,
        name=None,
        description=None,
        workflow_type=None,
        steps_json=None,
        role_scope_csv=None,
        collection_scope_ids_json=None,
        verified_knowledge_card_id=None,
    )
    assert wf.name == "Renamed" and wf.verified_knowledge_card_id == card
    await wf_repo.update(
        db_session,
        wf,
        name=None,
        description=None,
        workflow_type=None,
        steps_json=None,
        role_scope_csv=None,
        collection_scope_ids_json=None,
        verified_knowledge_card_id=None,
        _unset_vkc=True,
    )
    assert wf.verified_knowledge_card_id is None

    await wf_repo.delete(db_session, wf)
    assert await wf_repo.get(db_session, workflow_id=wf.id, organization_id=org.id) is None


@pytest.mark.asyncio
async def test_user_preferences_upsert_and_delete(db_session: AsyncSession) -> None:
    org, user = await seed_org(db_session)
    assert await pref_repo.get_or_none(db_session, organization_id=org.id, user_id=user.id) is None
    assert not await pref_repo.delete(db_session, organization_id=org.id, user_id=user.id)

    created = await pref_repo.upsert(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        preferred_scope="collection",
        preferred_collection_ids_json='["c"]',
        rag_profile_id=None,
        answer_language="de",
        extra_defaults_json=None,
    )
    assert created.preferred_scope == "collection" and created.answer_language == "de"
    again = await pref_repo.upsert(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        preferred_scope=None,
        preferred_collection_ids_json=None,
        rag_profile_id=None,
        answer_language="en",
        extra_defaults_json='{"k": 1}',
    )
    assert again.id == created.id
    assert again.preferred_scope is None and again.extra_defaults == '{"k": 1}'
    # Another organisation cannot see or delete the preference.
    assert await pref_repo.get_or_none(db_session, organization_id=uuid4(), user_id=user.id) is None
    assert not await pref_repo.delete(db_session, organization_id=uuid4(), user_id=user.id)
    assert await pref_repo.delete(db_session, organization_id=org.id, user_id=user.id)
    assert await pref_repo.get_or_none(db_session, organization_id=org.id, user_id=user.id) is None
