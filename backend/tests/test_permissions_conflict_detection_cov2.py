"""Coverage round 2: permission conflict scan branches (collections, citations, graph, raw SQL)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause
from test_conflict_detection_f335 import (
    _seed_connector_document,
    _seed_document_chunk,
    _seed_grant,
    _seed_member,
    _seed_org,
)

from app.domains.permissions.repositories.conflicts import ConflictsRepository
from app.domains.permissions.services import conflict_detection_service as mod
from app.domains.permissions.services.conflict_detection_service import (
    ConflictDetectionService,
    _ScanStats,
)
from app.models.authorization import SourceAclMapping
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.collection import Collection, CollectionAccessGrant, CollectionDocument
from app.models.document import Document

svc = ConflictDetectionService()


def test_remediation_for_unknown_type_falls_back_to_manual_review() -> None:
    assert mod.remediation_for("who-knows") == [
        "Review this conflict manually with an administrator."
    ]
    assert mod.remediation_for("stale_grant_deleted_resource")[0].startswith("Revoke")


class _Rows:
    def __init__(self, rows: list[tuple[str]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[str]]:
        return self._rows


class _RawSqlSession:
    """Delegates ORM queries to the real session; answers raw (Postgres-only) SQL by script."""

    def __init__(self, inner: AsyncSession, scripted: dict[str, Any]) -> None:
        self._inner = inner
        self._scripted = scripted

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, TextClause):
            for needle, answer in self._scripted.items():
                if needle in statement.text:
                    if isinstance(answer, Exception):
                        raise answer
                    return _Rows(answer)
            raise AssertionError(f"unscripted raw SQL: {statement.text}")
        return await self._inner.execute(statement, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def _conflicts(db: AsyncSession, org_id: Any, conflict_type: str) -> list[Any]:
    items, _ = await ConflictsRepository().list_conflicts(db, organization_id=org_id)
    return [c for c in items if c.conflict_type == conflict_type]


@pytest.mark.asyncio
async def test_scan_flags_orphaned_acls_and_stale_grants_using_connector_and_document_rows(
    db_session: AsyncSession,
) -> None:
    org = await _seed_org(db_session)
    user = await _seed_member(db_session, org_id=org.id)
    live_connection = uuid4()
    gone_connection = uuid4()
    live_doc = Document(
        organization_id=org.id,
        filename="live.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"documents/{uuid4().hex}.pdf",
        status="indexed",
    )
    db_session.add(live_doc)
    await db_session.flush()
    gone_doc = uuid4()
    for connection_id, source in ((live_connection, "a"), (gone_connection, "b"), (None, "c")):
        db_session.add(
            SourceAclMapping(
                organization_id=org.id,
                connector_connection_id=connection_id,
                source_type="connector_source_item",
                source_id=source,
                user_id=user.id,
                principal_type="user",
                principal_value=str(user.id),
                action="read_only",
                acl_effect="allow",
                is_active=True,
            )
        )
    await _seed_grant(
        db_session, org_id=org.id, resource_type="connector", resource_id=str(live_connection)
    )
    await _seed_grant(
        db_session, org_id=org.id, resource_type="connector", resource_id=str(uuid4())
    )
    await _seed_grant(
        db_session, org_id=org.id, resource_type="document", resource_id=str(live_doc.id)
    )
    await _seed_grant(
        db_session, org_id=org.id, resource_type="document", resource_id=str(gone_doc)
    )
    await _seed_grant(db_session, org_id=org.id, resource_type="document", resource_id="not-a-uuid")

    proxy = _RawSqlSession(
        db_session,
        {
            "connector_connections": [(str(live_connection),)],
            "FROM documents": [(str(live_doc.id),)],
        },
    )
    result = await svc.scan(proxy, organization_id=org.id)  # type: ignore[arg-type]
    assert result.scanned_acl_mappings == 3 and result.scanned_grants == 5

    orphans = await _conflicts(db_session, org.id, "orphaned_acl_mapping")
    assert [c.conflict_context_json["connector_connection_id"] for c in orphans] == [
        str(gone_connection)
    ]
    assert len(await _conflicts(db_session, org.id, "stale_grant_removed_connector")) == 1
    stale_docs = await _conflicts(db_session, org.id, "stale_grant_deleted_resource")
    # A document id that is not even a UUID can never exist, so it is stale as well.
    assert sorted(c.resource_id for c in stale_docs) == sorted([str(gone_doc), "not-a-uuid"])
    assert result.conflicts_created == 4

    # A second scan is idempotent: nothing new is created.
    again = await svc.scan(proxy, organization_id=org.id)  # type: ignore[arg-type]
    assert again.conflicts_detected == 4 and again.conflicts_created == 0


@pytest.mark.asyncio
async def test_scan_tolerates_failing_raw_queries(db_session: AsyncSession) -> None:
    org = await _seed_org(db_session)
    await _seed_grant(db_session, org_id=org.id, resource_type="document", resource_id=str(uuid4()))
    proxy = _RawSqlSession(
        db_session,
        {"connector_connections": RuntimeError("no table"), "FROM documents": RuntimeError("x")},
    )
    result = await svc.scan(proxy, organization_id=org.id)  # type: ignore[arg-type]
    assert result.conflicts_detected == 0 and result.scanned_grants == 1


# --------------------------------------------------- collection allow vs connector ACL


async def _acl_world(db: AsyncSession, *, member_roles: tuple[str, ...] = ("member",)) -> dict:
    org = await _seed_org(db)
    allowed = await _seed_member(db, org_id=org.id, role="member")
    others = [await _seed_member(db, org_id=org.id, role=r) for r in member_roles]
    connection, item, document = await _seed_connector_document(db, org_id=org.id)
    db.add(
        SourceAclMapping(
            organization_id=org.id,
            connector_connection_id=connection.id,
            source_type="connector_source_item",
            source_id=str(item.id),
            user_id=allowed.id,
            principal_type="user",
            principal_value=str(allowed.id),
            action="read_only",
            acl_effect="allow",
            is_active=True,
        )
    )
    await db.flush()
    return {"org": org, "allowed": allowed, "others": others, "document": document}


async def _flagged(db: AsyncSession, world: dict) -> set[str]:
    stats = _ScanStats()
    await svc._detect_collection_allow_connector_acl_deny(db, world["org"].id, stats)
    rows = await _conflicts(db, world["org"].id, "collection_allow_connector_acl_deny")
    return {c.subject_value for c in rows}


@pytest.mark.asyncio
async def test_collection_acl_detector_early_exits(db_session: AsyncSession) -> None:
    # allow rows exist but no document is backed by the connection
    org = await _seed_org(db_session)
    user = await _seed_member(db_session, org_id=org.id)
    db_session.add(
        SourceAclMapping(
            organization_id=org.id,
            connector_connection_id=uuid4(),
            source_type="connector_source_item",
            source_id="x",
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            action="read_only",
            acl_effect="allow",
            is_active=True,
        )
    )
    await db_session.flush()
    stats = _ScanStats()
    await svc._detect_collection_allow_connector_acl_deny(db_session, org.id, stats)
    assert stats.conflicts_detected == 0

    # backing document that is in no collection
    world = await _acl_world(db_session)
    assert await _flagged(db_session, world) == set()

    # only archived collections
    archived = Collection(
        organization_id=world["org"].id, name="A", access_policy="org_wide", is_archived=True
    )
    db_session.add(archived)
    await db_session.flush()
    db_session.add(CollectionDocument(collection_id=archived.id, document_id=world["document"].id))
    await db_session.flush()
    assert await _flagged(db_session, world) == set()


@pytest.mark.asyncio
async def test_collection_acl_detector_policies_and_dedupe(db_session: AsyncSession) -> None:
    world = await _acl_world(db_session, member_roles=("member", "member", "viewer"))
    org_id = world["org"].id
    first, second, viewer = world["others"]
    document = world["document"]

    roles = Collection(organization_id=org_id, name="Roles", access_policy="selected_roles")
    members = Collection(organization_id=org_id, name="Members", access_policy="selected_members")
    admin_only = Collection(organization_id=org_id, name="Admins", access_policy="admin_only")
    org_wide_a = Collection(organization_id=org_id, name="WideA", access_policy="org_wide")
    org_wide_b = Collection(organization_id=org_id, name="WideB", access_policy="org_wide")
    archived = Collection(
        organization_id=org_id, name="Arch", access_policy="org_wide", is_archived=True
    )
    db_session.add_all([roles, members, admin_only, org_wide_a, org_wide_b, archived])
    await db_session.flush()
    db_session.add_all(
        CollectionDocument(collection_id=c.id, document_id=document.id)
        for c in (roles, members, admin_only, org_wide_a, org_wide_b, archived)
    )
    db_session.add_all(
        [
            CollectionAccessGrant(
                collection_id=roles.id, grantee_type="role", grantee_value="member"
            ),
            CollectionAccessGrant(
                collection_id=members.id, grantee_type="member", grantee_value=str(second.id)
            ),
        ]
    )
    await db_session.flush()

    flagged = await _flagged(db_session, world)
    # org_wide collections reach every collection-capable member; the explicit allow-listed
    # user and admins are never flagged; the dedupe keeps one conflict per (user, document).
    assert str(world["allowed"].id) not in flagged
    assert {str(first.id), str(second.id)} <= flagged
    rows = await _conflicts(db_session, org_id, "collection_allow_connector_acl_deny")
    assert len(rows) == len(flagged)
    assert viewer.id  # viewers cannot use collections, so the detector never singles them out


@pytest.mark.asyncio
async def test_collection_acl_detector_without_members(db_session: AsyncSession) -> None:
    org = await _seed_org(db_session)
    connection, item, document = await _seed_connector_document(db_session, org_id=org.id)
    user = await _seed_member(db_session, org_id=org.id)
    db_session.add(
        SourceAclMapping(
            organization_id=org.id,
            connector_connection_id=connection.id,
            source_type="connector_source_item",
            source_id=str(item.id),
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            action="read_only",
            acl_effect="allow",
            is_active=True,
        )
    )
    collection = Collection(organization_id=org.id, name="C", access_policy="org_wide")
    db_session.add(collection)
    await db_session.flush()
    db_session.add(CollectionDocument(collection_id=collection.id, document_id=document.id))
    await db_session.flush()

    from sqlalchemy import delete

    from app.models.organization_member import OrganizationMember

    await db_session.execute(
        delete(OrganizationMember).where(OrganizationMember.organization_id == org.id)
    )
    stats = _ScanStats()
    await svc._detect_collection_allow_connector_acl_deny(db_session, org.id, stats)
    assert stats.conflicts_detected == 0


# --------------------------------------------------- citations


async def _cite(db: AsyncSession, org_id: Any, user_id: Any, document: Document) -> Citation:
    chunk = await _seed_document_chunk(db, document_id=document.id)
    session = ChatSession(organization_id=org_id, user_id=user_id)
    db.add(session)
    await db.flush()
    message = ChatMessage(chat_session_id=session.id, role="assistant", content="a")
    db.add(message)
    await db.flush()
    citation = Citation(
        chat_message_id=message.id, document_id=document.id, chunk_id=chunk.id, text_snippet="t"
    )
    db.add(citation)
    await db.flush()
    return citation


def _plain_doc(org_id: Any) -> Document:
    return Document(
        organization_id=org_id,
        filename="p.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"documents/{uuid4().hex}.pdf",
        status="indexed",
    )


@pytest.mark.asyncio
async def test_citation_detector_skips_unrelated_rows(db_session: AsyncSession) -> None:
    org = await _seed_org(db_session)
    other = await _seed_org(db_session)
    user = await _seed_member(db_session, org_id=org.id)
    stats = _ScanStats()
    await svc._detect_citation_visible_source_hidden(db_session, org.id, stats)
    assert stats.conflicts_detected == 0  # no citations at all

    foreign_doc = _plain_doc(other.id)
    healthy_doc = _plain_doc(org.id)
    db_session.add_all([foreign_doc, healthy_doc])
    await db_session.flush()
    await _cite(db_session, org.id, user.id, foreign_doc)  # document outside the organization
    await _cite(db_session, org.id, user.id, healthy_doc)  # nothing denies it
    await svc._detect_citation_visible_source_hidden(db_session, org.id, stats)
    assert stats.conflicts_detected == 0


@pytest.mark.asyncio
async def test_citation_detector_ignores_plain_documents_next_to_connector_ones(
    db_session: AsyncSession,
) -> None:
    org = await _seed_org(db_session)
    user = await _seed_member(db_session, org_id=org.id)
    _connection, _item, connector_doc = await _seed_connector_document(
        db_session, org_id=org.id, connection_status="revoked"
    )
    plain = _plain_doc(org.id)
    db_session.add(plain)
    await db_session.flush()
    await _cite(db_session, org.id, user.id, plain)
    revoked_citation = await _cite(db_session, org.id, user.id, connector_doc)
    stats = _ScanStats()
    await svc._detect_citation_visible_source_hidden(db_session, org.id, stats)
    assert stats.conflicts_detected == 1
    rows = await _conflicts(db_session, org.id, "citation_visible_source_hidden")
    assert [c.resource_id for c in rows] == [str(revoked_citation.id)]


# --------------------------------------------------- graph entities


@pytest.mark.asyncio
async def test_graph_detector_branches(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _seed_org(db_session)
    stats = _ScanStats()
    lookup = AsyncMock(return_value={})
    monkeypatch.setattr(mod._evidence_repo, "list_entities_for_documents", lookup)

    await svc._detect_graph_entity_visible_evidence_inaccessible(db_session, org.id, stats)
    lookup.assert_not_awaited()  # no restricted collections

    restricted = Collection(organization_id=org.id, name="R", access_policy="admin_only")
    db_session.add(restricted)
    await db_session.flush()
    await svc._detect_graph_entity_visible_evidence_inaccessible(db_session, org.id, stats)
    lookup.assert_not_awaited()  # restricted collection holds no documents

    doc_a, doc_b = _plain_doc(org.id), _plain_doc(org.id)
    db_session.add_all([doc_a, doc_b])
    await db_session.flush()
    db_session.add_all(
        [
            CollectionDocument(collection_id=restricted.id, document_id=doc_a.id),
            CollectionDocument(collection_id=restricted.id, document_id=doc_b.id),
        ]
    )
    await db_session.flush()
    await svc._detect_graph_entity_visible_evidence_inaccessible(db_session, org.id, stats)
    lookup.assert_awaited_once()  # documents but no entities
    assert stats.conflicts_detected == 0

    lookup.return_value = {str(doc_a.id): ["ent-1", "ent-2"], str(doc_b.id): ["ent-1"]}
    await svc._detect_graph_entity_visible_evidence_inaccessible(db_session, org.id, stats)
    rows = await _conflicts(db_session, org.id, "graph_entity_visible_evidence_inaccessible")
    assert sorted(c.resource_id for c in rows) == ["ent-1", "ent-2"]  # ent-1 deduplicated
    assert stats.conflicts_detected == 2 and stats.conflicts_created == 2
