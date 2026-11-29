"""Filter-branch coverage for ``UsageRepository`` audit-log and usage-event queries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.repositories.usage import UsageRepository
from app.models import Organization, OrganizationMember, User
from app.models.enums import OrganizationRole

repo = UsageRepository()
DOC_ID = uuid4()
COLLECTION_ID = uuid4()
RESOURCE_ID = uuid4()


@pytest_asyncio.fixture
async def org(db_session: AsyncSession) -> tuple[UUID, UUID]:
    organization = Organization(name="usage-cov", slug="usage-cov")
    db_session.add(organization)
    await db_session.flush()
    user = User(
        organization_id=organization.id,
        external_auth_id="usage-cov-user",
        email="usage-cov@example.com",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=organization.id, user_id=user.id, role=OrganizationRole.owner.value
        )
    )
    await db_session.flush()
    return organization.id, user.id


async def _audit_fixture(db: AsyncSession, org_id: UUID, user_id: UUID) -> dict[str, UUID]:
    rows = {
        "meta": await repo.create_audit_log(
            db,
            organization_id=org_id,
            user_id=user_id,
            action="auth.login",
            resource_type="session",
            resource_id=RESOURCE_ID,
            metadata={
                "actor_email": "Alice@Example.com",
                "request_id": "REQ-1",
                "session_id": "Sess-A",
                "ip_address": "10.0.0.7",
                "severity": "HIGH",
                "result": "success",
                "document_id": str(DOC_ID),
                "collection_id": str(COLLECTION_ID),
            },
        ),
        "doc": await repo.create_audit_log(
            db,
            organization_id=org_id,
            user_id=None,
            action="document.view",
            resource_type="document",
            resource_id=DOC_ID,
            metadata={"status_code": "500", "chat_session_id": "chat-9", "ip": "192.168.1.5"},
        ),
        "col": await repo.create_audit_log(
            db,
            organization_id=org_id,
            user_id=user_id,
            action="collection.view",
            resource_type="collection",
            resource_id=COLLECTION_ID,
            metadata={"outcome": "denied"},
        ),
        "plain": await repo.create_audit_log(
            db, organization_id=org_id, user_id=user_id, action="other", resource_type="x"
        ),
    }
    return {name: row.id for name, row in rows.items()}


async def _ids(db: AsyncSession, org_id: UUID, **filters: object) -> set[UUID]:
    logs = await repo.list_audit_logs(db, organization_id=org_id, **filters)  # type: ignore[arg-type]
    return {log.id for log in logs}


async def test_audit_filters_each_narrow_the_result(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    ids = await _audit_fixture(db_session, org_id, user_id)
    other_org = uuid4()

    assert await _ids(db_session, other_org) == set()
    assert await _ids(db_session, org_id, user_id=user_id) == {
        ids["meta"],
        ids["col"],
        ids["plain"],
    }
    assert await _ids(db_session, org_id, system_actor_only=True) == {ids["doc"]}
    assert await _ids(db_session, org_id, actor_email="alice@") == {ids["meta"]}
    assert await _ids(db_session, org_id, action="other") == {ids["plain"]}
    assert await _ids(db_session, org_id, resource_type="document") == {ids["doc"]}
    assert await _ids(db_session, org_id, resource_id=RESOURCE_ID) == {ids["meta"]}
    assert await _ids(db_session, org_id, request_id="req-1") == {ids["meta"]}
    assert await _ids(db_session, org_id, session_id="sess-a") == {ids["meta"]}
    assert await _ids(db_session, org_id, session_id="CHAT-9") == {ids["doc"]}
    assert await _ids(db_session, org_id, ip_address="10.0.0") == {ids["meta"]}
    assert await _ids(db_session, org_id, ip_address="192.168") == {ids["doc"]}
    # The resource_type branch compares CAST(resource_id AS TEXT) with the dashed UUID
    # string, which only matches on PostgreSQL; SQLite stores UUIDs without dashes.
    by_document = await _ids(db_session, org_id, document_id=DOC_ID)
    assert ids["meta"] in by_document
    assert by_document <= {ids["meta"], ids["doc"]}
    by_collection = await _ids(db_session, org_id, collection_id=COLLECTION_ID)
    assert ids["meta"] in by_collection
    assert by_collection <= {ids["meta"], ids["col"]}
    assert await _ids(db_session, org_id, severity="high") == {ids["meta"]}


async def test_audit_result_and_search_filters(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    ids = await _audit_fixture(db_session, org_id, user_id)

    assert await _ids(db_session, org_id, result="success") == {ids["meta"]}
    assert await _ids(db_session, org_id, result="failure") == {ids["doc"], ids["col"]}
    assert await _ids(db_session, org_id, result="unknown") == {ids["plain"]}
    assert await _ids(db_session, org_id, search="DOCUMENT.VIEW") == {ids["doc"]}
    assert await _ids(db_session, org_id, search="req-1") == {ids["meta"]}


async def test_audit_date_window_and_counts(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    await _audit_fixture(db_session, org_id, user_id)
    now = datetime.now(UTC).replace(tzinfo=None)

    assert len(await _ids(db_session, org_id, from_created_at=now - timedelta(days=1))) == 4
    assert await _ids(db_session, org_id, from_created_at=now + timedelta(days=1)) == set()
    assert len(await _ids(db_session, org_id, to_created_at=now + timedelta(days=1))) == 4
    assert await _ids(db_session, org_id, to_created_at=now - timedelta(days=1)) == set()


async def test_usage_event_filters_and_aggregates(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    for event_type, model in (("chat.query", "m1"), ("chat.stream", "m2"), ("upload.done", "m1")):
        await repo.create_usage_event(
            db_session,
            organization_id=org_id,
            user_id=user_id,
            event_type=event_type,
            model_name=model,
            input_tokens=10,
            output_tokens=5,
        )
    await repo.create_usage_event(
        db_session, organization_id=org_id, user_id=None, event_type="", model_name=None
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    past, future = now - timedelta(days=1), now + timedelta(days=1)

    assert len(await repo.list_usage_events(db_session, organization_id=org_id)) == 4
    assert (
        len(await repo.list_usage_events(db_session, organization_id=org_id, user_id=user_id)) == 3
    )
    assert (
        len(await repo.list_usage_events(db_session, organization_id=org_id, from_created_at=past))
        == 4
    )
    assert (
        await repo.list_usage_events(db_session, organization_id=org_id, from_created_at=future)
        == []
    )
    assert (
        await repo.list_usage_events(db_session, organization_id=org_id, to_created_at=past) == []
    )
    assert (
        len(await repo.list_usage_events(db_session, organization_id=org_id, to_created_at=future))
        == 4
    )

    chat_m1 = await repo.list_usage_events_filtered(
        db_session, organization_id=org_id, model_name="m1", event_type_prefix="chat", limit=5
    )
    assert [e.event_type for e in chat_m1] == ["chat.query"]
    assert (
        len(await repo.list_usage_events_filtered(db_session, organization_id=org_id, limit=2)) == 2
    )

    windowed = await repo.list_usage_events_filtered(
        db_session,
        organization_id=org_id,
        from_created_at=past,
        to_created_at=future,
        user_id=user_id,
    )
    assert {e.event_type for e in windowed} == {"chat.query", "chat.stream", "upload.done"}
    assert (
        await repo.list_usage_events_filtered(
            db_session, organization_id=org_id, user_id=user_id, from_created_at=future
        )
        == []
    )
    assert (
        await repo.list_usage_events_filtered(
            db_session, organization_id=org_id, user_id=uuid4(), to_created_at=past
        )
        == []
    )

    assert await repo.count_active_users(db_session, organization_id=org_id) == 1
    assert (
        await repo.count_active_users(db_session, organization_id=org_id, from_created_at=future)
        == 0
    )
    assert (
        await repo.count_active_users(db_session, organization_id=org_id, to_created_at=past) == 0
    )
    assert (
        await repo.count_active_users(
            db_session, organization_id=org_id, from_created_at=past, to_created_at=future
        )
        == 1
    )

    areas = await repo.count_events_by_feature_area(db_session, organization_id=org_id)
    assert areas == {"chat": 2, "upload": 1, "unknown": 1}
    assert (
        await repo.count_events_by_feature_area(
            db_session, organization_id=org_id, from_created_at=future
        )
        == {}
    )
    assert (
        await repo.count_events_by_feature_area(
            db_session, organization_id=org_id, to_created_at=past
        )
        == {}
    )
    assert await repo.count_events_by_feature_area(
        db_session, organization_id=org_id, from_created_at=past, to_created_at=future
    ) == {"chat": 2, "upload": 1, "unknown": 1}
