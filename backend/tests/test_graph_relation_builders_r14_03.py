"""Metadata relation builders (R14-03): one test group per builder, isolation, safety."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_vector_fakes import quiet_similarity
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders import (
    CoCitationsBuilder,
    CollectionsBuilder,
    DuplicatesBuilder,
    FoldersBuilder,
    NearDuplicatesBuilder,
    TopicsBuilder,
    VersionsBuilder,
    metadata_relation_builders,
    metadata_relation_service,
)
from app.domains.graph.services.relation_builders._common import folder_id, topic_id
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.collection import Collection, CollectionDocument
from app.models.connector import ExternalItem
from app.models.document import Document, DocumentChunk
from app.models.metadata import DocumentMetadata, MetadataField
from app.models.organization import Organization
from app.models.user import User

T = DocumentRelationType
BASE = datetime(2026, 1, 1, tzinfo=UTC)


class World:
    """Two organizations, each with a user; documents are created on demand."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.orgs: list[Organization] = []
        self.users: list[User] = []
        self.count = 0

    async def org(self) -> int:
        suffix = uuid4().hex[:10]
        org = Organization(name=f"Rel {suffix}", slug=f"rel-{suffix}")
        self.session.add(org)
        await self.session.flush()
        user = User(
            organization_id=org.id, external_auth_id=f"r-{suffix}", email=f"r-{suffix}@x.test"
        )
        self.session.add(user)
        await self.session.flush()
        self.orgs.append(org)
        self.users.append(user)
        return len(self.orgs) - 1

    async def doc(self, org: int = 0, **fields: Any) -> Document:
        self.count += 1
        values: dict[str, Any] = {
            "organization_id": self.orgs[org].id,
            "uploaded_by_user_id": self.users[org].id,
            "filename": f"doc-{self.count}.txt",
            "file_type": "txt",
            "storage_bucket": "documents",
            "storage_object_key": f"uploads/{uuid4()}.txt",
            "status": "indexed",
            "created_at": BASE + timedelta(minutes=self.count),
        }
        values.update(fields)
        document = Document(**values)
        self.session.add(document)
        await self.session.flush()
        return document


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    await w.org()
    return w


def _keys(rows: Any) -> set[tuple[str, str, str]]:
    return {(r.relation_type.value, r.from_id, r.to_id) for r in rows}


def test_factory_wires_every_builder_with_distinct_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without Neo4j: the relations between documents that need PostgreSQL only.
    assert [b.name for b in metadata_relation_builders()] == [
        "references",
        "versions",
        "amendments",
        "duplicates",
        "near_duplicates",
        "parts",
        "identifiers",
    ]
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    builders = metadata_relation_builders()
    owned = [t for b in builders for t in b.relation_types]
    assert len(owned) == len(set(owned)) == 15
    assert metadata_relation_service().relation_types == tuple(
        t for t in DocumentRelationType if t in owned
    )


# --- versions -------------------------------------------------------------------------


async def test_supersedes_both_directions_and_organization_scope(world: World) -> None:
    new = await world.doc()
    old = await world.doc(superseded_by_document_id=new.id)
    foreign = await world.doc(1)
    # A pointer into another organization is never an edge.
    stray = await world.doc(superseded_by_document_id=foreign.id)
    builder = VersionsBuilder()
    expected = {("SUPERSEDES", str(new.id), str(old.id))}
    assert _keys(await builder.build(world.session, old)) == expected
    assert _keys(await builder.build(world.session, new)) == expected
    assert await builder.build(world.session, stray) == []
    assert await builder.build(world.session, foreign) == []


async def test_version_of_links_neighbours_by_file_name(world: World) -> None:
    v1 = await world.doc(filename="Plan.pdf", checksum="a")
    v2 = await world.doc(filename="plan.PDF", checksum="b")
    v3 = await world.doc(filename="plan.pdf", checksum="c")
    await world.doc(1, filename="plan.pdf", checksum="d")  # other organization
    builder = VersionsBuilder()
    middle = await builder.build(world.session, v2)
    assert _keys(middle) == {
        ("VERSION_OF", str(v2.id), str(v1.id)),
        ("VERSION_OF", str(v3.id), str(v2.id)),
    }
    assert all(r.confidence == 0.7 and r.source is RelationSource.METADATA for r in middle)
    assert _keys(await builder.build(world.session, v1)) == {("VERSION_OF", str(v2.id), str(v1.id))}


async def test_version_of_ignores_duplicates_and_inactive_documents(world: World) -> None:
    first = await world.doc(filename="a.txt", checksum="same")
    same_bytes = await world.doc(filename="a.txt", checksum="same")
    marked = await world.doc(filename="a.txt", checksum="x", duplicate_of_document_id=first.id)
    await world.doc(filename="a.txt", checksum="y", status="deleted")
    nameless = await world.doc(filename="")
    builder = VersionsBuilder()
    assert await builder.build(world.session, same_bytes) == []
    assert await builder.build(world.session, marked) == []
    assert await builder.build(world.session, nameless) == []
    # A document without a checksum still pairs by name.
    unhashed = await world.doc(filename="a.txt")
    assert any(
        r.relation_type is T.VERSION_OF for r in await builder.build(world.session, unhashed)
    )


# --- duplicates -----------------------------------------------------------------------


async def test_duplicates_from_explicit_link_and_checksum(world: World) -> None:
    original = await world.doc(checksum="h1")
    copy = await world.doc(checksum="h1")
    linked = await world.doc(checksum="h2", duplicate_of_document_id=original.id)
    await world.doc(checksum="h1", status="deleting")
    foreign_copy = await world.doc(1, checksum="h1")
    builder = DuplicatesBuilder()
    from_original = await builder.build(world.session, original)
    assert _keys(from_original) == {
        ("DUPLICATE_OF", str(copy.id), str(original.id)),
        ("DUPLICATE_OF", str(linked.id), str(original.id)),
    }
    assert _keys(await builder.build(world.session, copy)) == {
        ("DUPLICATE_OF", str(copy.id), str(original.id))
    }
    assert _keys(await builder.build(world.session, linked)) == {
        ("DUPLICATE_OF", str(linked.id), str(original.id))
    }
    assert await builder.build(world.session, foreign_copy) == []


async def test_duplicates_handle_missing_checksum_and_foreign_pointer(world: World) -> None:
    foreign = await world.doc(1)
    pointing = await world.doc(duplicate_of_document_id=foreign.id)
    plain = await world.doc()
    gone = await world.doc(checksum="g", status="deleted")
    builder = DuplicatesBuilder()
    assert await builder.build(world.session, pointing) == []
    assert await builder.build(world.session, plain) == []
    assert await builder.build(world.session, gone) == []


# --- collections ----------------------------------------------------------------------


async def test_collections_membership_scoped_to_organization(world: World) -> None:
    document = await world.doc()
    mine = Collection(organization_id=world.orgs[0].id, name="Mine")
    archived = Collection(organization_id=world.orgs[0].id, name="Old", is_archived=True)
    foreign = Collection(organization_id=world.orgs[1].id, name="Theirs")
    world.session.add_all([mine, archived, foreign])
    await world.session.flush()
    world.session.add_all(
        [
            CollectionDocument(collection_id=c.id, document_id=document.id)
            for c in (mine, archived, foreign)
        ]
    )
    await world.session.flush()
    rows = await CollectionsBuilder().build(world.session, document)
    assert _keys(rows) == {("IN_COLLECTION", str(document.id), str(mine.id))}


# --- folders --------------------------------------------------------------------------


async def _item(world: World, pid: str, parent: str | None, conn: UUID, org: int = 0) -> Any:
    item = ExternalItem(
        organization_id=world.orgs[org].id,
        connection_id=conn,
        provider_item_id=pid,
        provider_parent_id=parent,
        item_type="cloud_file",
        title=pid,
        source_url="https://example.test/x",
        content_hash="0" * 64,
        source_updated_at=BASE,
    )
    world.session.add(item)
    await world.session.flush()
    return item


async def test_folders_walk_parent_chain_without_looping(world: World) -> None:
    conn = uuid4()
    leaf = await _item(world, "file", "f3", conn)
    await _item(world, "f3", "f2", conn)
    await _item(world, "f2", "f1", conn)
    await _item(world, "f1", "f3", conn)  # cycle back to f3
    document = await world.doc(connector_external_item_id=leaf.id)
    org = str(world.orgs[0].id)
    ids = {n: folder_id(org, str(conn), n) for n in ("f1", "f2", "f3")}
    rows = await FoldersBuilder().build(world.session, document)
    assert _keys(rows) == {
        ("IN_FOLDER", str(document.id), ids["f3"]),
        ("CHILD_OF", ids["f3"], ids["f2"]),
        ("CHILD_OF", ids["f2"], ids["f1"]),
    }


async def test_folders_skip_uploads_roots_and_foreign_items(world: World) -> None:
    conn = uuid4()
    builder = FoldersBuilder()
    assert await builder.build(world.session, await world.doc()) == []
    root = await _item(world, "root-file", None, conn)
    assert (
        await builder.build(world.session, await world.doc(connector_external_item_id=root.id))
        == []
    )
    foreign = await _item(world, "x", "p", conn, org=1)
    assert (
        await builder.build(world.session, await world.doc(connector_external_item_id=foreign.id))
        == []
    )


async def test_folders_without_parent_row_still_yield_in_folder(world: World) -> None:
    conn = uuid4()
    item = await _item(world, "file", "top", conn)
    document = await world.doc(connector_external_item_id=item.id)
    rows = await FoldersBuilder().build(world.session, document)
    assert [r.relation_type for r in rows] == [T.IN_FOLDER]


# --- topics ---------------------------------------------------------------------------


async def test_topics_from_taxonomy_values(world: World) -> None:
    document = await world.doc()
    org = world.orgs[0].id

    async def field(name: str, kind: str, active: bool = True, owner: Any = org) -> MetadataField:
        row = MetadataField(
            organization_id=owner,
            name=name,
            display_name=name,
            field_type=kind,
            is_active=active,
        )
        world.session.add(row)
        await world.session.flush()
        return row

    dept = await field("department", "select")
    tags = await field("tags", "multi_select")
    free = await field("notes", "text")
    off = await field("retired", "select", active=False)
    other = await field("department", "select", owner=world.orgs[1].id)
    values = [
        (dept, "Legal", None, org),
        (tags, None, ["Alpha", "alpha", " Beta ", 3, ""], org),
        (free, "ignored", None, org),
        (off, "ignored", None, org),
        (other, "Elsewhere", None, world.orgs[1].id),
    ]
    for f, text, as_json, owner in values:
        world.session.add(
            DocumentMetadata(
                document_id=document.id,
                field_id=f.id,
                organization_id=owner,
                value_text=text,
                value_json=as_json,
            )
        )
    await world.session.flush()
    rows = await TopicsBuilder().build(world.session, document)
    o = str(org)
    assert _keys(rows) == {
        ("HAS_TOPIC", str(document.id), topic_id(o, "department", "Legal")),
        ("HAS_TOPIC", str(document.id), topic_id(o, "tags", "alpha")),
        ("HAS_TOPIC", str(document.id), topic_id(o, "tags", "beta")),
    }
    legal = next(r for r in rows if r.properties.get("value") == "Legal")
    assert legal.properties == {"field_key": "department", "value": "Legal"}
    assert topic_id(o, "Tags", "ALPHA") == topic_id(o, "tags", "alpha ")


# --- near duplicates ------------------------------------------------------------------


async def _chunks(world: World, document: Document, hashes: list[str], **extra: Any) -> None:
    for index, value in enumerate(hashes):
        world.session.add(
            DocumentChunk(
                document_id=document.id,
                organization_id=document.organization_id,
                chunk_index=index,
                text="t",
                token_count=1,
                embedding_model="m",
                index_version=extra.get("index_version", settings.document_index_version),
                chunk_hash=value,
                chunk_type=extra.get("chunk_type", "text"),
            )
        )
    await world.session.flush()


async def test_near_duplicates_threshold_scope_and_properties(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_near_duplicate_threshold", 0.7)
    monkeypatch.setattr(settings, "graph_near_duplicate_min_chunks", 3)
    base = await world.doc(checksum="k0")
    close = await world.doc(checksum="k1")
    far = await world.doc(checksum="k2")
    same_bytes = await world.doc(checksum="k0")
    tiny = await world.doc()
    foreign = await world.doc(1)
    deleted = await world.doc(status="deleted")
    other_version = await world.doc()
    hashes = ["h1", "h2", "h3", "h4", "h5"]
    await _chunks(world, base, hashes)
    await _chunks(world, close, [*hashes[:4], "z"])  # 4 shared of 5
    await _chunks(world, far, [*hashes[:2], "p", "q", "r"])  # 2 of 5
    await _chunks(world, same_bytes, hashes)
    await _chunks(world, tiny, hashes[:2])
    await _chunks(world, foreign, hashes)
    await _chunks(world, deleted, hashes)
    await _chunks(world, other_version, hashes, index_version="eval-x")
    rows = await NearDuplicatesBuilder().build(world.session, base)
    assert _keys(rows) == {("NEAR_DUPLICATE_OF", *sorted((str(base.id), str(close.id))))}
    assert rows[0].properties == {"overlap": 0.8, "shared_chunks": 4}
    # Small documents and documents without enough text chunks have no relations.
    assert await NearDuplicatesBuilder().build(world.session, tiny) == []
    assert await NearDuplicatesBuilder().build(world.session, await world.doc()) == []


async def test_near_duplicates_ignore_non_text_chunks_and_nothing_shared(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_near_duplicate_min_chunks", 2)
    a = await world.doc()
    b = await world.doc()
    c = await world.doc()
    await _chunks(world, a, ["a1", "a2", "a3"])
    await _chunks(world, b, ["a1", "a2", "a3"], chunk_type="table")
    await _chunks(world, c, ["c1", "c2"])
    assert await NearDuplicatesBuilder().build(world.session, a) == []


# --- co-citations ---------------------------------------------------------------------


async def _answer(world: World, docs: list[Document], org: int = 0) -> None:
    chat = ChatSession(organization_id=world.orgs[org].id, user_id=world.users[org].id, title="t")
    world.session.add(chat)
    await world.session.flush()
    message = ChatMessage(chat_session_id=chat.id, role="assistant", content="answer")
    world.session.add(message)
    await world.session.flush()
    for document in docs:
        world.session.add(
            Citation(
                chat_message_id=message.id,
                document_id=document.id,
                chunk_id=uuid4(),
                text_snippet="s",
            )
        )
    await world.session.flush()


async def test_co_citations_count_answers_and_respect_minimum(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_co_citation_min_count", 2)
    a, b, c, gone = (await world.doc(), await world.doc(), await world.doc(), await world.doc())
    gone.status = "deleted"
    foreign = await world.doc(1)
    await _answer(world, [a, b, c, gone])
    await _answer(world, [a, b, b])
    await _answer(world, [a, foreign], org=1)
    rows = await CoCitationsBuilder().build(world.session, a)
    assert [({r.from_id, r.to_id}, r.properties, r.source) for r in rows] == [
        ({str(a.id), str(b.id)}, {"count": 2}, RelationSource.USAGE)
    ]
    monkeypatch.setattr(settings, "graph_co_citation_min_count", 1)
    rows = await CoCitationsBuilder().build(world.session, a)
    assert {i for r in rows for i in (r.from_id, r.to_id)} == {str(a.id), str(b.id), str(c.id)}


async def test_builders_never_return_rows_of_another_organization(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet_similarity(monkeypatch)
    a = await world.doc(0, checksum="same", filename="x.txt")
    b = await world.doc(1, checksum="same", filename="x.txt")
    for builder in metadata_relation_builders():
        for document in (a, b):
            rows: list[DocumentRelation] = list(await builder.build(world.session, document))
            assert all(r.organization_id == str(document.organization_id) for r in rows)
            assert all(str(a.id) not in (r.from_id, r.to_id) or document is a for r in rows)


async def test_builder_cap_limits_rows(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "graph_relations_max_per_builder", 2)
    document = await world.doc()
    collections = [Collection(organization_id=world.orgs[0].id, name=f"c{i}") for i in range(4)]
    world.session.add_all(collections)
    await world.session.flush()
    world.session.add_all(
        CollectionDocument(collection_id=c.id, document_id=document.id) for c in collections
    )
    await world.session.flush()
    assert len(await CollectionsBuilder().build(world.session, document)) == 2
