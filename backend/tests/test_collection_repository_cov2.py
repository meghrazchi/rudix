"""Coverage round 2 for CollectionRepository (real SQLite session)."""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.collections.repositories.collections import CollectionRepository
from app.domains.documents.repositories.documents import DocumentRepository
from app.models import Organization, User
from app.models.enums import DocumentStatus

repo = CollectionRepository()


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, UUID]:
    org = Organization(name="Coll Org", slug=f"coll-org-{uuid4().hex[:8]}")
    other_org = Organization(name="Other Coll Org", slug=f"coll-other-{uuid4().hex[:8]}")
    db_session.add_all([org, other_org])
    await db_session.flush()
    owner = User(
        organization_id=org.id,
        external_auth_id=f"coll-owner-{uuid4().hex[:6]}",
        email=f"owner-{uuid4().hex[:6]}@example.com",
    )
    member = User(
        organization_id=org.id,
        external_auth_id=f"coll-member-{uuid4().hex[:6]}",
        email=f"member-{uuid4().hex[:6]}@example.com",
    )
    db_session.add_all([owner, member])
    await db_session.flush()
    return {
        "org_id": org.id,
        "other_org_id": other_org.id,
        "owner_id": owner.id,
        "member_id": member.id,
    }


async def _document(db_session: AsyncSession, ids: dict[str, UUID], name: str) -> UUID:
    document = await DocumentRepository().create_document(
        db_session,
        organization_id=ids["org_id"],
        uploaded_by_user_id=ids["owner_id"],
        filename=name,
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"{uuid4().hex}/{name}",
        status=DocumentStatus.indexed.value,
    )
    return document.id


async def test_update_applies_review_and_rule_fields(
    db_session: AsyncSession, seeded: dict[str, UUID]
) -> None:
    collection = await repo.create(
        db_session,
        organization_id=seeded["org_id"],
        owner_id=seeded["owner_id"],
        name="  Policies  ",
        description=None,
        access_policy="org_wide",
    )
    assert collection.name == "Policies"
    updated = await repo.update(
        db_session,
        collection=collection,
        name=" Renamed ",
        description="",
        access_policy="admin_only",
        review_status="needs_review",
        review_owner_id=seeded["member_id"],
        review_due_date=date(2026, 6, 1),
        expiry_date=date(2027, 1, 1),
        trust_level="verified",
        rule_schema={"match": "all", "conditions": []},
    )
    assert updated.name == "Renamed"
    assert updated.description is None
    assert updated.access_policy == "admin_only"
    assert updated.review_status == "needs_review"
    assert updated.review_owner_id == seeded["member_id"]
    assert updated.review_due_date == date(2026, 6, 1)
    assert updated.expiry_date == date(2027, 1, 1)
    assert updated.trust_level == "verified"
    assert updated.rule_schema == {"match": "all", "conditions": []}

    cleared = await repo.update(db_session, collection=updated, clear_rule_schema=True)
    assert cleared.rule_schema is None


async def test_count_review_status_and_dynamic_listing(
    db_session: AsyncSession, seeded: dict[str, UUID]
) -> None:
    org_id, owner_id = seeded["org_id"], seeded["owner_id"]
    plain = await repo.create(
        db_session,
        organization_id=org_id,
        owner_id=owner_id,
        name="Plain",
        description=None,
        access_policy="org_wide",
    )
    dynamic = await repo.create(
        db_session,
        organization_id=org_id,
        owner_id=owner_id,
        name="Dynamic",
        description=None,
        access_policy="org_wide",
    )
    await repo.update(db_session, collection=plain, review_status="stale")
    ruled = await repo.set_rules(
        db_session, collection=dynamic, rule_schema={"match": "any", "conditions": []}
    )
    assert ruled.is_dynamic is True

    assert (
        await repo.count(
            db_session,
            organization_id=org_id,
            user_id=owner_id,
            user_roles=["admin"],
            review_status="stale",
        )
        == 1
    )
    stale = await repo.list(
        db_session,
        organization_id=org_id,
        user_id=owner_id,
        user_roles=["admin"],
        review_status="stale",
    )
    assert [c.id for c in stale] == [plain.id]
    active = await repo.list_dynamic_active(db_session, organization_id=org_id)
    assert [c.id for c in active] == [dynamic.id]
    assert await repo.list_dynamic_active(db_session, organization_id=seeded["other_org_id"]) == []

    await repo.archive(db_session, collection=dynamic)
    assert await repo.list_dynamic_active(db_session, organization_id=org_id) == []


async def test_document_membership_queries(
    db_session: AsyncSession, seeded: dict[str, UUID]
) -> None:
    org_id, owner_id, member_id = seeded["org_id"], seeded["owner_id"], seeded["member_id"]
    visible = await repo.create(
        db_session,
        organization_id=org_id,
        owner_id=owner_id,
        name="Visible",
        description=None,
        access_policy="org_wide",
    )
    hidden = await repo.create(
        db_session,
        organization_id=org_id,
        owner_id=owner_id,
        name="Hidden",
        description=None,
        access_policy="admin_only",
    )
    document_id = await _document(db_session, seeded, "a.pdf")

    assert (
        await repo.set_document_collections(
            db_session, document_id=document_id, organization_id=org_id, collection_ids=[]
        )
        == []
    )
    attached = await repo.set_document_collections(
        db_session,
        document_id=document_id,
        organization_id=org_id,
        collection_ids=[visible.id, hidden.id],
    )
    assert {c.id for c in attached} == {visible.id, hidden.id}

    as_member = await repo.get_document_collections(
        db_session,
        document_id=document_id,
        organization_id=org_id,
        user_id=member_id,
        user_roles=["member"],
    )
    assert [c.id for c in as_member] == [visible.id]
    as_admin = await repo.get_document_collections(
        db_session,
        document_id=document_id,
        organization_id=org_id,
        user_id=owner_id,
        user_roles=["admin"],
    )
    assert {c.id for c in as_admin} == {visible.id, hidden.id}

    listed = await repo.list_documents(
        db_session, collection_id=visible.id, review_status="nonexistent"
    )
    assert listed == ([], 0)
    current, total = await repo.list_documents(db_session, collection_id=visible.id)
    assert total == 1
    assert [d.id for d in current] == [document_id]

    owner = await repo.get_owner(db_session, user_id=owner_id)
    assert owner is not None
    assert owner.id == owner_id
    assert await repo.get_owner(db_session, user_id=uuid4()) is None
