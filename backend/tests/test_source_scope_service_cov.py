from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.chat.schemas.chat import SourceScopeRequest
from app.domains.chat.services.source_scope_service import SourceScopeService
from app.models.collection import Collection, CollectionDocument
from app.models.connector import (
    ConnectorConnection,
    ConnectorProvider,
    ExternalItem,
    ExternalSource,
)
from app.models.connector_source import SourceDocument
from app.models.document import Document
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.organization import Organization
from app.models.user import User

MEMBER = [OrganizationRole.member.value]
ADMIN = [OrganizationRole.admin.value]


@dataclass
class World:
    org: Organization
    user: User
    open_collection: Collection
    admin_collection: Collection
    conn_active: ConnectorConnection
    conn_revoked: ConnectorConnection
    source: ExternalSource
    item_active: ExternalItem
    item_revoked: ExternalItem
    item_deleted: ExternalItem
    uploaded: Document
    direct: Document
    revoked: Document
    deleted: Document
    stale: Document
    pending: Document


def _doc(org: Organization, user: User, name: str, **kw: object) -> Document:
    status = kw.pop("status", DocumentStatus.indexed.value)
    return Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename=name,
        file_type=str(kw.pop("file_type", "pdf")),
        storage_bucket="documents",
        storage_object_key=f"documents/{uuid4()}.pdf",
        status=status,
        checksum=uuid4().hex * 2,
        ingestion_source="connector",
        **kw,
    )


def _item(org: Organization, conn: ConnectorConnection, key: str, **kw: object) -> ExternalItem:
    return ExternalItem(
        organization_id=org.id,
        connection_id=conn.id,
        provider_item_id=key,
        item_type="wiki_page",
        title=key,
        source_url="https://example.test/x",
        content_hash="a" * 64,
        source_updated_at=datetime.now(UTC),
        sync_version=1,
        visibility="org_wide",
        metadata_json={},
        permissions_json={},
        **kw,
    )


async def build_world(db: AsyncSession) -> World:
    org = Organization(name="Scope Org", slug=f"scope-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex}",
        email=f"{uuid4().hex}@example.com",
        display_name="Scope User",
    )
    db.add(user)
    await db.flush()
    open_c = Collection(organization_id=org.id, name="Open", access_policy="org_wide")
    admin_c = Collection(organization_id=org.id, name="Admins", access_policy="admin_only")
    provider = ConnectorProvider(
        key=f"notion-{uuid4().hex[:6]}",
        display_name="Notion",
        auth_type="oauth2",
        capabilities_json=[],
        config_schema_json={},
        rate_limits_json=[],
        export_formats_json=[],
        is_enabled=True,
    )
    db.add_all([open_c, admin_c, provider])
    await db.flush()
    conns = []
    for status in ("active", "revoked"):
        conn = ConnectorConnection(
            organization_id=org.id,
            provider_id=provider.id,
            display_name=f"Conn {status}",
            status=status,
            auth_config_json={},
            created_by_user_id=user.id,
        )
        conns.append(conn)
    db.add_all(conns)
    await db.flush()
    source = ExternalSource(
        organization_id=org.id,
        connection_id=conns[0].id,
        provider_source_id="src-1",
        source_type="workspace",
        name="Source One",
    )
    db.add(source)
    await db.flush()
    i_active = _item(org, conns[0], "p1", external_source_id=source.id)
    i_revoked = _item(org, conns[1], "p2")
    i_deleted = _item(org, conns[0], "p3", deleted_at=datetime.now(UTC))
    db.add_all([i_active, i_revoked, i_deleted])
    await db.flush()
    uploaded = _doc(org, user, "up.pdf", file_type="pdf")
    uploaded.ingestion_source = "upload"
    direct = _doc(org, user, "direct.docx", file_type="docx")
    direct.connector_external_item_id = i_active.id
    revoked = _doc(org, user, "rev.pdf")
    revoked.connector_external_item_id = i_revoked.id
    deleted = _doc(org, user, "del.pdf")
    deleted.connector_external_item_id = i_deleted.id
    stale = _doc(org, user, "stale.pdf")
    pending = _doc(org, user, "pend.pdf", status=DocumentStatus.processing.value)
    db.add_all([uploaded, direct, revoked, deleted, stale, pending])
    await db.flush()
    db.add_all(
        [
            SourceDocument(
                organization_id=org.id,
                external_item_id=i_active.id,
                document_id=stale.id,
                content_hash="c" * 64,
                sync_version=99,
                status="active",
                collection_id=open_c.id,
            ),
            CollectionDocument(collection_id=open_c.id, document_id=uploaded.id),
            CollectionDocument(collection_id=admin_c.id, document_id=direct.id),
        ]
    )
    await db.flush()
    return World(
        org, user, open_c, admin_c, conns[0], conns[1], source, i_active, i_revoked,
        i_deleted, uploaded, direct, revoked, deleted, stale, pending,
    )  # fmt: skip


async def resolve(
    db: AsyncSession,
    w: World,
    scope: SourceScopeRequest | None,
    roles: list[str] = MEMBER,
    explicit: list[UUID] | None = None,
) -> tuple[set[UUID] | None, str | None]:
    out = await SourceScopeService().resolve_document_ids(
        db,
        organization_id=w.org.id,
        user_id=w.user.id,
        user_roles=roles,
        source_scope=scope,
        explicit_document_ids=explicit,
    )
    return (set(out.document_ids) if out.document_ids is not None else None), out.label


@pytest.mark.asyncio
async def test_no_scope_and_all_scope(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    assert await resolve(db_session, w, None) == (None, None)
    dup = [w.uploaded.id, w.uploaded.id]
    ids, label = await resolve(db_session, w, None, explicit=dup)
    assert ids == {w.uploaded.id} and label is None
    ids, label = await resolve(db_session, w, SourceScopeRequest(), explicit=dup)
    assert ids == {w.uploaded.id} and label == "All sources"
    svc = SourceScopeService()
    # mode all without filters never reaches the private resolver in practice
    assert (
        await svc._document_ids_for_scope(
            db_session,
            organization_id=w.org.id,
            user_id=w.user.id,
            user_roles=MEMBER,
            source_scope=SourceScopeRequest(),
        )
        is None
    )


@pytest.mark.asyncio
async def test_all_mode_with_filter_unfiltered_documents(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    ids, label = await resolve(db_session, w, SourceScopeRequest(document_types=["docx"]))
    assert ids == {w.direct.id}
    assert label is None


@pytest.mark.asyncio
async def test_uploaded_mode_excludes_connector_docs(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    ids, label = await resolve(db_session, w, SourceScopeRequest(mode="uploaded"))
    assert w.uploaded.id in ids  # type: ignore[operator]
    assert w.direct.id not in ids  # type: ignore[operator]
    assert w.pending.id not in ids  # type: ignore[operator]
    assert label == "Uploaded"
    ids, _ = await resolve(
        db_session, w, SourceScopeRequest(mode="uploaded", sync_statuses=["uploaded"])
    )
    assert w.uploaded.id in ids and w.direct.id not in ids  # type: ignore[operator]


@pytest.mark.asyncio
async def test_collections_mode(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    empty, label = await resolve(db_session, w, SourceScopeRequest(mode="collections"))
    assert empty == set() and label == "Collections"
    open_id, admin_id = str(w.open_collection.id), str(w.admin_collection.id)
    scope = SourceScopeRequest(mode="collections", collection_ids=[open_id, "not-a-uuid"])
    ids, label = await resolve(db_session, w, scope)
    assert ids == {w.uploaded.id, w.stale.id}
    assert label == "Collections · 2 collection(s)"
    # Member cannot reach an admin-only collection; unknown ids are ignored.
    denied = SourceScopeRequest(mode="collections", collection_ids=[admin_id, str(uuid4())])
    assert (await resolve(db_session, w, denied))[0] == set()
    # Admin roles bypass the repository check and may read it.
    ids, _ = await resolve(db_session, w, denied, roles=ADMIN)
    assert ids == {w.direct.id}
    only_bad = SourceScopeRequest(mode="collections", collection_ids=["zzz"])
    assert (await resolve(db_session, w, only_bad, roles=ADMIN))[0] == set()
    # Collections combined with a connector filter use the existing joins.
    combo = SourceScopeRequest(collection_ids=[open_id], provider_keys=["x"])
    assert (await resolve(db_session, w, combo))[0] == set()


@pytest.mark.asyncio
async def test_connector_modes_require_a_filter(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    for mode in ("connector_sources", "connector_items"):
        ids, label = await resolve(db_session, w, SourceScopeRequest(mode=mode))  # type: ignore[arg-type]
        assert ids == set()
        assert label == mode.replace("_", " ").title()


@pytest.mark.asyncio
async def test_connector_filters(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    conn_id = str(w.conn_active.id)
    scope = SourceScopeRequest(mode="connector_sources", connection_ids=[conn_id])
    ids, label = await resolve(db_session, w, scope)
    # Revoked connection and soft-deleted items are never returned.
    assert ids == {w.direct.id, w.stale.id}
    assert label == "Connector Sources · 1 connection(s)"
    bad_conn = SourceScopeRequest(mode="connector_sources", connection_ids=["x"])
    assert (await resolve(db_session, w, bad_conn))[0] == set()
    rev = SourceScopeRequest(mode="connector_sources", connection_ids=[str(w.conn_revoked.id)])
    assert (await resolve(db_session, w, rev))[0] == set()

    by_source = SourceScopeRequest(
        mode="connector_sources", provider_source_ids=[" src-1 ", "src-1"]
    )
    ids, label = await resolve(db_session, w, by_source)
    assert ids == {w.direct.id, w.stale.id}
    assert label == "Connector Sources · src-1"
    blank = SourceScopeRequest(mode="connector_sources", provider_source_ids=["  "])
    assert (await resolve(db_session, w, blank))[0] == set()

    by_ext_source = SourceScopeRequest(
        mode="connector_sources", external_source_ids=[str(w.source.id), "bad"]
    )
    ids, label = await resolve(db_session, w, by_ext_source)
    assert ids == {w.direct.id, w.stale.id}
    assert label == "Connector Sources · 2 source(s)"
    assert (
        await resolve(
            db_session, w, SourceScopeRequest(mode="connector_sources", external_source_ids=["b"])
        )
    )[0] == set()

    by_item = SourceScopeRequest(mode="connector_items", external_item_ids=[str(w.item_active.id)])
    ids, label = await resolve(db_session, w, by_item)
    assert ids == {w.direct.id, w.stale.id}
    assert label == "Connector Items · 1 item(s)"
    bad_item = SourceScopeRequest(mode="connector_items", external_item_ids=["b"])
    assert (await resolve(db_session, w, bad_item))[0] == set()

    provider_scope = SourceScopeRequest(mode="connector_sources", provider_keys=["nope"])
    assert (await resolve(db_session, w, provider_scope))[0] == set()


@pytest.mark.asyncio
async def test_sync_status_filters(db_session: AsyncSession) -> None:
    w = await build_world(db_session)

    async def run(*statuses: str) -> set[UUID] | None:
        scope = SourceScopeRequest(sync_statuses=list(statuses))  # type: ignore[arg-type]
        return (await resolve(db_session, w, scope))[0]

    active = await run("active")
    assert active is not None
    assert w.direct.id in active and w.revoked.id not in active and w.deleted.id not in active
    assert await run("revoked") is not None
    assert await run("deleted") is not None
    both = await run("active", "revoked")
    assert both is not None and w.direct.id in both and w.revoked.id not in both
    # Unknown/uploaded statuses add no connector clause.
    assert await run("unknown") is not None
    stale = await run("stale")
    assert stale == {w.stale.id}
    # stale joins source documents; the other statuses are folded in too.
    mixed = await run("stale", "active")
    assert mixed is not None and w.stale.id in mixed
    assert await run("stale", "uploaded") == {w.stale.id}
    assert await run("stale", "deleted") is not None
    assert await run("stale", "revoked") is not None


@pytest.mark.xfail(
    strict=True,
    reason="source_scope_service.py ~L141-149: item filters force active connection and "
    "non-deleted item, so revoked/deleted sync_statuses can never match",
)
@pytest.mark.asyncio
async def test_revoked_sync_status_returns_revoked_connector_documents(
    db_session: AsyncSession,
) -> None:
    w = await build_world(db_session)
    ids, _ = await resolve(db_session, w, SourceScopeRequest(sync_statuses=["revoked"]))
    assert ids is not None and w.revoked.id in ids


@pytest.mark.asyncio
async def test_blank_provider_source_ids_after_normalisation(db_session: AsyncSession) -> None:
    w = await build_world(db_session)
    scope = SourceScopeRequest.model_construct(
        mode="connector_sources",
        provider_keys=[],
        connection_ids=[],
        provider_source_ids=["  "],
        external_source_ids=[],
        external_item_ids=[],
        collection_ids=[],
        document_types=[],
        sync_statuses=[],
    )
    assert (await resolve(db_session, w, scope))[0] == set()


def test_sync_status_clause_and_connector_clause_branches() -> None:
    svc = SourceScopeService()
    assert svc._sync_status_clause([]) is None
    assert svc._sync_status_clause(["  "]) is None
    assert svc._sync_status_clause(["unknown"]) is None
    for status in ("uploaded", "active", "deleted", "revoked", "stale"):
        assert svc._sync_status_clause([status]) is not None
    assert svc._connector_status_clause([]) is None
    assert svc._connector_status_clause(["uploaded"]) is None
    assert svc._connector_status_clause(["active"]) is not None
    assert svc._connector_status_clause(["active", "revoked"]) is not None
    assert svc._connector_status_clause(["deleted"]) is not None


def test_label_and_helpers() -> None:
    label = SourceScopeService._build_label
    assert label(SourceScopeRequest()) is None
    assert label(SourceScopeRequest(provider_keys=["a", "b", "c"])) == "a, b"
    assert label(SourceScopeRequest(provider_source_ids=["s1", "s2"])) == "s1, s2"
    assert label(SourceScopeRequest(collection_ids=["c"])) == "1 collection(s)"
    assert label(SourceScopeRequest(document_types=["pdf"])) is None
    parse = SourceScopeService._parse_string_list
    assert parse([" a ", "a", "", "b"]) == ["a", "b"]
    u = uuid4()
    assert SourceScopeService._parse_uuid_list([str(u), str(u), "nope"]) == [u]
    assert SourceScopeService._is_uuid("nope") is False
