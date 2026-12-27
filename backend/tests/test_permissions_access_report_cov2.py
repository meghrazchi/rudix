"""Coverage round 2: access report charts, row sources, labels and filters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_permissions_access_report_f354 import _grant, _make_member, _make_org

from app.domains.permissions.repositories.conflicts import ConflictsRepository
from app.domains.permissions.services import permissions_access_report_service as mod
from app.domains.permissions.services.permissions_access_report_service import (
    PermissionsAccessFilters,
    PermissionsAccessReportService,
)
from app.models.authorization import ResourceAccessDeny, SourceAclMapping
from app.models.collection import Collection, CollectionDocument
from app.models.connector import (
    ConnectorConnection,
    ConnectorPermissionReview,
    ConnectorProvider,
)
from app.models.document import Document
from app.models.enums import ConnectorAuthType, ConnectorConnectionStatus
from app.models.usage import AuditLog

svc = PermissionsAccessReportService()


def test_helpers() -> None:
    assert mod._is_valid_uuid(None) is False
    assert mod._is_valid_uuid("not-a-uuid") is False
    assert mod._is_valid_uuid(str(uuid4())) is True
    assert mod._email_domain("") == "" and mod._email_domain("no-at") == ""
    assert mod._email_domain("A@Example.COM") == "example.com"
    today = datetime.now(tz=UTC).date()
    start, end = mod._resolve_range(today, today - timedelta(days=3))
    assert (start, end) == (today - timedelta(days=3), today)
    default_start, default_end = mod._resolve_range(None, None)
    assert (default_end - default_start).days == 29


def _doc(org_id, **kw) -> Document:
    return Document(
        organization_id=org_id,
        filename=kw.pop("filename", "d.pdf"),
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"documents/{uuid4().hex}.pdf",
        status="indexed",
        **kw,
    )


async def _connection(db: AsyncSession, org_id, name: str) -> ConnectorConnection:
    provider = ConnectorProvider(
        key=f"pa_{uuid4().hex[:6]}",
        display_name="PA",
        auth_type=ConnectorAuthType.api_token.value,
        capabilities_json=[],
        config_schema_json={},
        rate_limits_json=[],
        export_formats_json=[],
        is_enabled=True,
    )
    db.add(provider)
    await db.flush()
    conn = ConnectorConnection(
        organization_id=org_id,
        provider_id=provider.id,
        display_name=name,
        status=ConnectorConnectionStatus.active.value,
        auth_config_json={},
    )
    db.add(conn)
    await db.flush()
    return conn


@pytest.mark.asyncio
async def test_charts_cover_roles_distribution_conflicts_broad_users_and_failures(
    db_session: AsyncSession,
) -> None:
    org = await _make_org(db_session)
    member = await _make_member(db_session, org, role="member", email="m@test.com")
    await _make_member(db_session, org, role="admin")
    ghost_admin = await _make_member(db_session, org, role="member")
    other = await _make_org(db_session)

    live_doc = _doc(org.id)
    restricted_doc = _doc(org.id)
    db_session.add_all([live_doc, restricted_doc])
    await db_session.flush()
    open_collection = Collection(organization_id=org.id, name="Open", access_policy="org_wide")
    closed_collection = Collection(
        organization_id=org.id, name="Closed", access_policy="admin_only"
    )
    archived = Collection(
        organization_id=org.id, name="Arch", access_policy="org_wide", is_archived=True
    )
    db_session.add_all([open_collection, closed_collection, archived])
    await db_session.flush()
    db_session.add_all(
        [
            CollectionDocument(collection_id=open_collection.id, document_id=live_doc.id),
            CollectionDocument(collection_id=closed_collection.id, document_id=restricted_doc.id),
            CollectionDocument(collection_id=archived.id, document_id=restricted_doc.id),
        ]
    )
    db_session.add(_grant(org_id=org.id, user_id=member.id, resource_id=str(live_doc.id)))
    # A wildcard grant makes a non-admin member a broad-access user.
    db_session.add(_grant(org_id=org.id, user_id=member.id, resource_id=None))
    now = datetime.now(tz=UTC)
    db_session.add(
        AuditLog(
            organization_id=org.id,
            action=mod.AUTHZ_ACCESS_DENIED,
            resource_type="document",
            created_at=now,
        )
    )
    db_session.add(
        AuditLog(
            organization_id=other.id,
            action=mod.AUTHZ_ACCESS_DENIED,
            resource_type="document",
            created_at=now,
        )
    )
    await ConflictsRepository().create_conflict(
        db_session,
        organization_id=org.id,
        subject_type="user",
        subject_value=str(member.id),
        user_id=member.id,
        role_name="member",
        resource_type="collection",
        resource_id=str(open_collection.id),
        action="read_only",
        conflict_type="role_allow_resource_deny",
        severity_db="high",
        conflict_summary="c",
    )
    await db_session.commit()

    charts = await svc.get_charts(
        db_session, organization_id=org.id, from_date=now.date(), to_date=now.date()
    )
    assert {(r.role, r.count) for r in charts.users_by_role} == {("admin", 1), ("member", 2)}
    dist = {r.access_source: r.count for r in charts.access_distribution}
    assert dist == {
        "explicit_grant": 2,
        "connector_acl": 0,
        "inherited_org_wide": 1,
        "inherited_restricted": 1,
    }
    assert [(r.resource_type, r.count) for r in charts.conflicts_by_resource_type] == [
        ("collection", 1)
    ]
    assert [r.email for r in charts.broad_access_users] == ["m@test.com"]
    assert charts.broad_access_users[0].name == "PA User"
    assert charts.broad_access_users[0].role == "member"
    assert [(p.date, p.count) for p in charts.failed_access_attempts] == [
        (now.date().isoformat(), 1)
    ]
    assert ghost_admin.id  # a member without grants is never reported as broad access


@pytest.mark.asyncio
async def test_orphaned_grants_cover_documents_and_connectors(db_session: AsyncSession) -> None:
    org = await _make_org(db_session)
    live_doc = _doc(org.id)
    db_session.add(live_doc)
    conn = await _connection(db_session, org.id, "Live conn")
    await db_session.flush()
    for resource_type, resource_id in [
        ("document", str(live_doc.id)),
        ("document", str(uuid4())),
        ("document", "not-a-uuid"),
        ("connector", str(conn.id)),
        ("connector", str(uuid4())),
        ("connector", "bad"),
        ("collection", str(uuid4())),
    ]:
        db_session.add(_grant(org_id=org.id, resource_type=resource_type, resource_id=resource_id))
    await db_session.commit()
    assert await svc._count_orphaned_grants(db_session, organization_id=org.id) == 4
    empty = await _make_org(db_session)
    assert await svc._count_orphaned_grants(db_session, organization_id=empty.id) == 0


@pytest.mark.asyncio
async def test_rows_include_denies_acls_conflicts_labels_and_filters(
    db_session: AsyncSession,
) -> None:
    org = await _make_org(db_session)
    user = await _make_member(db_session, org, role="member", email="alice@test.com")
    doc = _doc(org.id, filename="handbook.pdf")
    collection = Collection(organization_id=org.id, name="Policies")
    db_session.add_all([doc, collection])
    conn = await _connection(db_session, org.id, "Drive")
    await db_session.flush()

    db_session.add(
        _grant(
            org_id=org.id,
            principal_type="role",
            principal_value="reviewer",
            resource_type="collection",
            resource_id=str(collection.id),
        )
    )
    db_session.add(
        ResourceAccessDeny(
            organization_id=org.id,
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            resource_type="document",
            resource_id=str(doc.id),
            action="read_only",
            status="active",
        )
    )
    db_session.add(
        ResourceAccessDeny(
            organization_id=org.id,
            user_id=None,
            principal_type="role",
            principal_value="viewer",
            resource_type="connector",
            resource_id=str(conn.id),
            action="read_only",
            status="active",
        )
    )
    # A rule without an effect gives nobody access and is left out of the report.
    db_session.add_all(
        [
            _grant(
                org_id=org.id,
                principal_type="team",
                principal_value="legal",
                resource_type="document",
                resource_id=None,
            ),
            ResourceAccessDeny(
                organization_id=org.id,
                principal_type="team",
                principal_value="legal",
                resource_type="document",
                action="read_only",
                status="active",
            ),
        ]
    )
    for principal_value, source_id in [(str(user.id), str(doc.id)), (str(user.id), "item-9")]:
        db_session.add(
            SourceAclMapping(
                organization_id=org.id,
                connector_connection_id=conn.id,
                source_type="document" if source_id == str(doc.id) else "connector_source_item",
                source_id=source_id,
                user_id=user.id,
                principal_type="user",
                principal_value=principal_value,
                action="read_only",
                acl_effect="allow",
                is_active=True,
            )
        )
    db_session.add(
        SourceAclMapping(
            organization_id=org.id,
            connector_connection_id=conn.id,
            source_type="connector_source_item",
            source_id="team-item",
            user_id=None,
            principal_type="team",
            principal_value="design",
            action="read_only",
            acl_effect="allow",
            is_active=True,
        )
    )
    await ConflictsRepository().create_conflict(
        db_session,
        organization_id=org.id,
        subject_type="team",
        subject_value="legal-orphan",
        user_id=None,
        role_name="viewer",
        resource_type="connector",
        resource_id=str(conn.id),
        action="read_only",
        conflict_type="role_allow_resource_deny",
        severity_db="high",
        conflict_summary="standalone",
    )
    await db_session.commit()

    everything = await svc.list_rows(
        db_session, organization_id=org.id, filters=PermissionsAccessFilters()
    )
    by_source: dict[str, list] = {}
    for row in everything.items:
        by_source.setdefault(row.access_source, []).append(row)
    assert set(by_source) == {"explicit_grant", "explicit_deny", "connector_acl", "conflict"}

    deny_doc = next(r for r in by_source["explicit_deny"] if r.resource_type == "document")
    assert deny_doc.access_level == "denied" and deny_doc.user_email == "alice@test.com"
    assert deny_doc.resource_label == "handbook.pdf" and deny_doc.role == "member"
    deny_team = next(r for r in by_source["explicit_deny"] if r.resource_type == "connector")
    assert deny_team.team is None and deny_team.role == "viewer" and deny_team.user_id is None
    assert deny_team.resource_label == "Drive"
    grant_row = by_source["explicit_grant"][0]
    assert grant_row.role == "reviewer" and grant_row.resource_label == "Policies"

    acl_ids = {r.resource_id for r in by_source["connector_acl"]}
    # The ACL for the document the user is explicitly denied on does not override the deny.
    assert acl_ids == {"item-9", "team-item"}
    team_acl = next(r for r in by_source["connector_acl"] if r.resource_id == "team-item")
    assert team_acl.team == "design" and team_acl.user_id is None and team_acl.role is None

    conflict_row = by_source["conflict"][0]
    assert conflict_row.access_level == "conflict" and conflict_row.conflict_status == "open"
    assert conflict_row.team == "legal-orphan" and conflict_row.role == "viewer"
    assert conflict_row.resource_label == "Drive"
    assert [r.resource_type for r in everything.items] == sorted(
        r.resource_type for r in everything.items
    )

    async def rows(**kw: str) -> list:
        result = await svc.list_rows(
            db_session, organization_id=org.id, filters=PermissionsAccessFilters(**kw)
        )
        return result.items

    assert {r.access_source for r in await rows(access_source="explicit_deny")} == {"explicit_deny"}
    assert {r.resource_type for r in await rows(resource_type="document")} == {"document"}
    assert [r.access_source for r in await rows(conflict_status="open")] == ["conflict"]
    assert {r.role for r in await rows(role="viewer")} == {"viewer"}
    assert [r.resource_label for r in await rows(search="HANDBOOK")] == ["handbook.pdf"]
    assert await rows(search="no-such-text") == []

    csv_text = await svc.build_export_csv(
        db_session, organization_id=org.id, filters=PermissionsAccessFilters(search="alice")
    )
    assert csv_text.splitlines()[0].startswith("user_name,user_email,role,team")
    assert "alice@test.com" in csv_text


@pytest.mark.asyncio
async def test_broad_access_rows_without_reasons_and_unknown_user_info(
    db_session: AsyncSession,
) -> None:
    org = await _make_org(db_session)
    assert await svc._user_info(db_session, user_ids=set()) == {}
    assert await svc._broad_access_user_rows(db_session, organization_id=org.id, members={}) == []
    review_conn = uuid4()
    member = await _make_member(db_session, org, role="member", email="")
    db_session.add(
        ConnectorPermissionReview(
            organization_id=org.id, connection_id=review_conn, is_broad_scope=True
        )
    )
    db_session.add(
        SourceAclMapping(
            organization_id=org.id,
            connector_connection_id=review_conn,
            source_type="connector_source_item",
            source_id="i",
            user_id=member.id,
            principal_type="user",
            principal_value=str(member.id),
            action="read_only",
            acl_effect="allow",
            is_active=True,
        )
    )
    await db_session.commit()
    result = await svc._broad_access_user_rows(
        db_session, organization_id=org.id, members={member.id: "member"}
    )
    assert [r.reason for r in result] == ["Allow-listed on a connector flagged as broad-scope"]
    assert result[0].role == "member"
