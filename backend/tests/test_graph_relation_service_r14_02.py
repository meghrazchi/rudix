"""GraphRelationService.sync_document (R14-02): diff, apply, retry, isolation.

Postgres is the test database (documents seeded per organization); Neo4j is the in-memory
``FakeGraph``. Builders are stand-ins for the R14-03 builders: they return whatever the
test says Postgres currently implies for a document.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_relation_fakes import FakeGraph
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.domains.graph.repositories.document_relation_repository import (
    DocumentRelationRepository,
)
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
    RelationSyncStatus,
)
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.models.document import Document
from app.models.organization import Organization
from app.models.user import User

T = DocumentRelationType


@dataclass
class Builder:
    """Returns ``rows[document_id]``; ``fail`` makes it raise."""

    relation_types: tuple[DocumentRelationType, ...]
    name: str = "test"
    rows: dict[str, list[DocumentRelation]] = field(default_factory=dict)
    fail: bool = False
    calls: int = 0

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("builder broke on private text: Quarterly secrets")
        return self.rows.get(str(document.id), [])


async def _seed(session: AsyncSession, count: int = 3) -> tuple[UUID, list[UUID]]:
    suffix = uuid4().hex[:10]
    org = Organization(name=f"Rel {suffix}", slug=f"rel-{suffix}")
    session.add(org)
    await session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"rel-{suffix}",
        email=f"rel-{suffix}@example.com",
    )
    session.add(user)
    await session.flush()
    ids = []
    for i in range(count):
        doc = Document(
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=f"doc-{i}.txt",
            file_type="txt",
            storage_bucket="documents",
            storage_object_key=f"uploads/{org.id}/{uuid4()}.txt",
            status="indexed",
        )
        session.add(doc)
        await session.flush()
        ids.append(doc.id)
    await session.commit()
    return org.id, ids


def _rel(org: UUID, t: DocumentRelationType, a: Any, b: Any, **kw: Any) -> DocumentRelation:
    return DocumentRelation(
        organization_id=str(org),
        relation_type=t,
        from_id=str(a),
        to_id=str(b),
        source=kw.pop("source", RelationSource.METADATA),
        **kw,
    )


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(settings, "graph_write_batch_size", 2)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


async def test_sync_creates_then_retry_writes_nothing(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, d3) = await _seed(db_session)
    builder = Builder(
        (T.SUPERSEDES, T.HAS_CHUNK, T.IN_COLLECTION),
        rows={
            str(d1): [
                _rel(org, T.SUPERSEDES, d2, d1),
                _rel(org, T.HAS_CHUNK, d1, "c1", properties={"chunk_index": 0}),
                _rel(org, T.HAS_CHUNK, d1, "c2", properties={"chunk_index": 1}),
                _rel(org, T.HAS_CHUNK, d1, "c3", properties={"chunk_index": 2}),
                _rel(org, T.IN_COLLECTION, d1, "col-1"),
            ]
        },
    )
    service = GraphRelationService([builder])
    first = await service.sync_document(db_session, org, d1)
    assert first.status is RelationSyncStatus.SYNCED and first.document_found
    assert (first.created, first.updated, first.deleted, first.unchanged) == (5, 0, 0, 0)
    assert first.write_batches == 4 and first.failed_batches == 0  # 1 + 2 + 1
    assert len(graph.rels) == 5

    writes = graph.write_transactions
    retry = await service.sync_document(db_session, org, d1)
    assert (retry.created, retry.updated, retry.deleted, retry.unchanged) == (0, 0, 0, 5)
    assert retry.write_batches == 0 and graph.write_transactions == writes
    assert len(graph.rels) == 5
    del d3


async def test_sync_updates_changed_and_deletes_stale(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, d3) = await _seed(db_session)
    builder = Builder(
        (T.REFERENCES,),
        rows={
            str(d1): [
                _rel(
                    org,
                    T.REFERENCES,
                    d1,
                    d2,
                    source=RelationSource.TEXT,
                    confidence=0.6,
                    properties={"anchor": "see X", "page_number": 2},
                ),
                _rel(org, T.REFERENCES, d1, d3, source=RelationSource.TEXT),
            ]
        },
    )
    service = GraphRelationService([builder])
    await service.sync_document(db_session, org, d1)

    changed = _rel(
        org,
        T.REFERENCES,
        d1,
        d2,
        source=RelationSource.TEXT,
        confidence=0.9,
        properties={"anchor": "see X"},
    )
    builder.rows[str(d1)] = [changed]
    result = await service.sync_document(db_session, org, d1)
    assert (result.created, result.updated, result.deleted, result.unchanged) == (0, 1, 1, 0)
    assert list(graph.rels) == [changed.relation_id]
    props = graph.rels[changed.relation_id]["props"]
    assert props["confidence"] == 0.9 and "page_number" not in props

    # Same values: a source change alone is a change too.
    builder.rows[str(d1)] = [changed.model_copy(update={"source": RelationSource.LLM})]
    assert (await service.sync_document(db_session, org, d1)).updated == 1


async def test_relations_seen_from_the_other_document_are_unchanged(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    edge = _rel(org, T.SIMILAR_TO, d2, d1, source=RelationSource.SIMILARITY, confidence=0.8)
    builder = Builder((T.SIMILAR_TO,), rows={str(d1): [edge], str(d2): [edge]})
    service = GraphRelationService([builder])
    await service.sync_document(db_session, org, d1)
    second = await service.sync_document(db_session, org, d2)
    assert second.unchanged == 1 and second.created == 0
    assert len(graph.rels) == 1


async def test_types_of_other_builders_are_never_deleted(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    similar = Builder(
        (T.SIMILAR_TO,),
        rows={str(d1): [_rel(org, T.SIMILAR_TO, d1, d2, source=RelationSource.SIMILARITY)]},
    )
    await GraphRelationService([similar]).sync_document(db_session, org, d1)

    metadata_only = GraphRelationService([Builder((T.SUPERSEDES,))])
    result = await metadata_only.sync_document(db_session, org, d1)
    assert result.deleted == 0 and len(graph.rels) == 1
    assert metadata_only.relation_types == (T.SUPERSEDES,)


async def test_a_failed_builder_keeps_its_relations(
    db_session: AsyncSession, graph: FakeGraph, capsys: pytest.CaptureFixture[str]
) -> None:
    org, (d1, d2, d3) = await _seed(db_session)
    versions = Builder(
        (T.VERSION_OF,), name="versions", rows={str(d1): [_rel(org, T.VERSION_OF, d1, d2)]}
    )
    # A second builder co-owning VERSION_OF: its rows of that type are held back too.
    other = Builder(
        (T.VERSION_OF, T.DUPLICATE_OF),
        name="other",
        rows={str(d1): [_rel(org, T.VERSION_OF, d1, d3), _rel(org, T.DUPLICATE_OF, d1, d3)]},
    )
    service = GraphRelationService([versions, other])
    await service.sync_document(db_session, org, d1)
    assert len(graph.rels) == 3

    versions.fail = True
    other.rows[str(d1)] = []
    result = await service.sync_document(db_session, org, d1)
    assert result.status is RelationSyncStatus.PARTIAL
    # VERSION_OF untouched (both edges stay); DUPLICATE_OF, owned only by "other", removed.
    assert result.deleted == 1
    assert sorted(r["type"] for r in graph.rels.values()) == ["VERSION_OF", "VERSION_OF"]
    captured = capsys.readouterr()
    assert "Quarterly secrets" not in captured.out + captured.err


async def test_failed_read_writes_nothing(db_session: AsyncSession, graph: FakeGraph) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    graph.fail_reads = True
    builder = Builder((T.SUPERSEDES,), rows={str(d1): [_rel(org, T.SUPERSEDES, d2, d1)]})
    result = await GraphRelationService([builder]).sync_document(db_session, org, d1)
    assert result.status is RelationSyncStatus.FAILED
    assert graph.write_transactions == 0 and graph.rels == {}


async def test_failed_batch_is_partial_and_retry_completes(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, _d2, _d3) = await _seed(db_session)
    rows = [_rel(org, T.HAS_CHUNK, d1, f"c{i}") for i in range(4)]
    service = GraphRelationService([Builder((T.HAS_CHUNK,), rows={str(d1): rows})])
    graph.fail_writes = {1}
    first = await service.sync_document(db_session, org, d1)
    assert first.status is RelationSyncStatus.PARTIAL
    assert (first.write_batches, first.failed_batches) == (1, 1)
    assert first.created == 2  # only the committed batch's rows are counted
    assert len(graph.rels) == 2

    retry = await service.sync_document(db_session, org, d1)
    assert retry.status is RelationSyncStatus.SYNCED
    assert (retry.created, retry.unchanged, retry.write_batches) == (2, 2, 1)
    assert len(graph.rels) == 4


async def test_failed_delete_batch_is_not_counted_as_deleted(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, _d2, _d3) = await _seed(db_session)
    builder = Builder(
        (T.HAS_CHUNK,), rows={str(d1): [_rel(org, T.HAS_CHUNK, d1, f"c{i}") for i in range(3)]}
    )
    service = GraphRelationService([builder])
    await service.sync_document(db_session, org, d1)
    builder.rows[str(d1)] = []
    graph.fail_writes = {graph.write_transactions + 1}  # the second delete batch
    result = await service.sync_document(db_session, org, d1)
    assert result.status is RelationSyncStatus.PARTIAL
    assert (result.deleted, result.write_batches, result.failed_batches) == (2, 1, 1)
    assert len(graph.rels) == 1


async def test_driver_lost_before_the_write_is_partial(
    db_session: AsyncSession, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The driver goes away between ``is_available()`` and the writes: nothing is counted."""
    org, (d1, d2, _d3) = await _seed(db_session)
    first = _rel(org, T.SUPERSEDES, d2, d1)
    builder = Builder((T.SUPERSEDES, T.HAS_CHUNK), rows={str(d1): [first]})
    service = GraphRelationService([builder])
    await service.sync_document(db_session, org, d1)
    builder.rows[str(d1)] = [_rel(org, T.HAS_CHUNK, d1, "c1")]

    original = DocumentRelationRepository.list_document_relations

    async def read_then_lose_driver(self: Any, **kw: Any) -> Any:
        stored = await original(self, **kw)
        monkeypatch.setattr(neo4j_module, "_neo4j_driver", None)
        return stored

    monkeypatch.setattr(
        DocumentRelationRepository, "list_document_relations", read_then_lose_driver
    )
    result = await service.sync_document(db_session, org, d1)
    assert result.status is RelationSyncStatus.PARTIAL
    assert (result.created, result.deleted, result.write_batches) == (0, 0, 0)
    assert result.failed_batches == 2  # one upsert batch, one delete batch
    assert list(graph.rels) == [first.relation_id]


async def test_missing_document_removes_its_relations(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    builder = Builder((T.SUPERSEDES,), rows={str(d1): [_rel(org, T.SUPERSEDES, d2, d1)]})
    service = GraphRelationService([builder])
    await service.sync_document(db_session, org, d1)
    gone = await db_session.get(Document, d1)
    await db_session.delete(gone)
    await db_session.commit()

    result = await service.sync_document(db_session, org, d1)
    assert result.document_found is False and result.deleted == 1
    assert builder.calls == 1 and graph.rels == {}


async def test_detached_relations_are_looked_up_by_id(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, _d2, _d3) = await _seed(db_session)
    folders = Builder(
        (T.IN_FOLDER, T.CHILD_OF),
        rows={
            str(d1): [
                _rel(org, T.IN_FOLDER, d1, "f-child"),
                _rel(org, T.CHILD_OF, "f-child", "f-root"),
            ]
        },
    )
    service = GraphRelationService([folders])
    assert (await service.sync_document(db_session, org, d1)).created == 2
    writes = graph.write_transactions
    retry = await service.sync_document(db_session, org, d1)
    assert retry.unchanged == 2 and graph.write_transactions == writes

    # Dropping CHILD_OF from the desired set does not delete it (not this document's edge).
    folders.rows[str(d1)] = [folders.rows[str(d1)][0]]
    assert (await service.sync_document(db_session, org, d1)).deleted == 0
    assert len(graph.rels) == 2

    graph.fail_reads = False
    folders.rows[str(d1)].append(_rel(org, T.CHILD_OF, "f-child", "f-root"))
    original = graph.read

    def _fail_by_id(cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if "relation_ids" in params:
            raise RuntimeError("by-id read failed")
        return original(cypher, params)

    graph.read = _fail_by_id  # type: ignore[method-assign]
    assert (await service.sync_document(db_session, org, d1)).status is RelationSyncStatus.FAILED


async def test_duplicate_rows_keep_the_highest_confidence(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    low = _rel(org, T.REFERENCES, d1, d2, source=RelationSource.TEXT, confidence=0.3)
    high = low.model_copy(update={"confidence": 0.7})
    builder = Builder((T.REFERENCES,), rows={str(d1): [low, high, low]})
    result = await GraphRelationService([builder]).sync_document(db_session, org, d1)
    assert result.created == 1
    assert graph.rels[low.relation_id]["props"]["confidence"] == 0.7


async def test_rows_of_unowned_types_are_rejected(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    builder = Builder((T.SUPERSEDES,), rows={str(d1): [_rel(org, T.DUPLICATE_OF, d1, d2)]})
    result = await GraphRelationService([builder]).sync_document(db_session, org, d1)
    assert result.rejected == 1 and graph.rels == {}


async def test_graph_unavailable_skips_postgres_and_writes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    org, (d1, _d2, _d3) = await _seed(db_session)
    builder = Builder((T.SUPERSEDES,))
    result = await GraphRelationService([builder]).sync_document(db_session, org, d1)
    assert result.status is RelationSyncStatus.GRAPH_UNAVAILABLE and builder.calls == 0


@pytest.mark.isolation
async def test_cross_organization_rows_and_documents_are_isolated(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org_a, (a1, a2, _a3) = await _seed(db_session)
    org_b, (b1, b2, _b3) = await _seed(db_session)
    b_edge = _rel(org_b, T.SUPERSEDES, b2, b1)
    await GraphRelationService([Builder((T.SUPERSEDES,), rows={str(b1): [b_edge]})]).sync_document(
        db_session, org_b, b1
    )

    # A builder bug naming organization B is dropped before anything is written.
    leaky = Builder(
        (T.SUPERSEDES,),
        rows={str(a1): [_rel(org_a, T.SUPERSEDES, a2, a1), _rel(org_b, T.SUPERSEDES, a1, b1)]},
    )
    result = await GraphRelationService([leaky]).sync_document(db_session, org_a, a1)
    assert result.rejected == 1 and result.created == 1
    assert {r["props"]["organization_id"] for r in graph.relations(str(org_a))} == {str(org_a)}

    # Syncing B's document under organization A finds no document and no relations in A,
    # so B's relation survives.
    empty = GraphRelationService([Builder((T.SUPERSEDES,))])
    cross = await empty.sync_document(db_session, org_a, b1)
    assert cross.document_found is False and cross.deleted == 0
    assert b_edge.relation_id in graph.rels
    assert len(graph.relations(str(org_b))) == 1
