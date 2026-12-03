"""REFERENCES edges belong to their source document (R14-05 review fix).

A document cited by more documents than ``GRAPH_RELATIONS_MAX_PER_BUILDER`` keeps its own
outgoing references, and its sync never deletes the edges other documents' syncs wrote, so
the incoming set does not depend on sync order. Neo4j is the in-memory ``FakeGraph``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from graph_relation_fakes import FakeGraph
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World
from test_graph_relation_service_r14_02 import Builder, _rel, _seed

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.domains.graph.schemas.document_relations import DocumentRelationType
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.domains.graph.services.relation_builders import ReferencesBuilder
from app.models.document import Document, DocumentChunk

pytestmark = pytest.mark.asyncio

T = DocumentRelationType
CAP = 3


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(settings, "graph_relations_max_per_builder", CAP)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    return w


async def _text(world: World, document: Document, text: str) -> None:
    world.session.add(
        DocumentChunk(
            document_id=document.id,
            organization_id=document.organization_id,
            chunk_index=0,
            text=text,
            token_count=1,
            embedding_model="m",
            index_version="v1",
        )
    )
    await world.session.flush()


async def _sync(world: World, document: Document) -> Any:
    service = GraphRelationService([ReferencesBuilder()])
    return await service.sync_document(world.session, document.organization_id, document.id)


def _edges(graph: FakeGraph) -> set[tuple[str, str]]:
    return {
        (r["start"][2], r["end"][2]) for r in graph.relations() if r["type"] == T.REFERENCES.value
    }


@dataclass
class Hub:
    hub: Document
    outgoing: set[tuple[str, str]]
    sources: list[Document] = field(default_factory=list)

    def incoming(self) -> set[tuple[str, str]]:
        return {(str(s.id), str(self.hub.id)) for s in self.sources}


async def _hub(world: World) -> Hub:
    """A hub cited by ``CAP + 2`` documents (0.9) that cites two weaker matches (0.75)."""
    hub = await world.doc(filename="Handbook.pdf")
    first = await world.doc(filename="Security_Standard-v2.docx")
    second = await world.doc(filename="Retention_Rules-v3.docx")
    await _text(world, hub, "Refer to Security Standard v2 today. Refer to Retention Rules v3 too.")
    result = Hub(hub, {(str(hub.id), str(first.id)), (str(hub.id), str(second.id))})
    for i in range(CAP + 2):
        source = await world.doc(filename=f"source-{i}.txt")
        await _text(world, source, "See Handbook for the rules.")
        result.sources.append(source)
    return result


async def test_hub_keeps_outgoing_edges_past_the_cap_of_incoming(
    world: World, graph: FakeGraph
) -> None:
    setup = await _hub(world)
    for source in setup.sources:
        await _sync(world, source)
    outcome = await _sync(world, setup.hub)
    assert (outcome.created, outcome.deleted) == (2, 0)
    assert _edges(graph) == setup.outgoing | setup.incoming()
    confidences = {
        r["props"]["confidence"]
        for r in graph.relations()
        if (r["start"][2], r["end"][2]) in setup.outgoing
    }
    assert confidences == {0.75}


@pytest.mark.parametrize("hub_first", [True, False])
async def test_incoming_set_is_stable_in_either_sync_order(
    world: World, graph: FakeGraph, hub_first: bool
) -> None:
    setup = await _hub(world)
    order = [setup.hub, *setup.sources] if hub_first else [*setup.sources, setup.hub]
    for document in order:
        await _sync(world, document)
    expected = setup.outgoing | setup.incoming()
    assert _edges(graph) == expected
    # Re-syncing in the opposite order, then the hub again, changes nothing.
    for document in [*reversed(order), setup.hub]:
        outcome = await _sync(world, document)
        assert (outcome.created, outcome.updated, outcome.deleted) == (0, 0, 0)
        assert _edges(graph) == expected


async def test_outgoing_edges_are_still_capped_and_targets_keep_them(
    world: World, graph: FakeGraph
) -> None:
    source = await world.doc(filename="s.txt")
    targets = [await world.doc(filename=f"{name}.pdf") for name in ("One", "Two", "Three", "Four")]
    targets.append(await world.doc(filename="Alpha_Guide-v1.docx"))
    await _text(
        world, source, "See One now. See Two now. See Three now. See Four now. See Alpha Guide v1."
    )
    await _sync(world, source)
    edges = _edges(graph)
    assert len(edges) == CAP
    assert {frm for frm, _ in edges} == {str(source.id)}
    # The weaker normalized-title match is the one the cap leaves out.
    assert (str(source.id), str(targets[-1].id)) not in edges
    for target in targets:
        outcome = await _sync(world, target)
        assert (outcome.created, outcome.deleted) == (0, 0)
    assert _edges(graph) == edges


async def test_a_deleted_hub_loses_edges_in_both_directions(world: World, graph: FakeGraph) -> None:
    setup = await _hub(world)
    for document in [setup.hub, *setup.sources]:
        await _sync(world, document)
    setup.hub.status = "delete_requested"
    await world.session.flush()
    outcome = await _sync(world, setup.hub)
    assert outcome.deleted == len(setup.outgoing) + len(setup.sources)
    assert _edges(graph) == set()


# --- service rules for outgoing-only builders -----------------------------------------


@dataclass
class OutgoingBuilder(Builder):
    outgoing_only: bool = True


async def test_service_rejects_incoming_rows_and_keeps_stored_incoming(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, d3) = await _seed(db_session)
    other = OutgoingBuilder((T.REFERENCES,))
    other.rows[str(d2)] = [_rel(org, T.REFERENCES, d2, d1)]
    await GraphRelationService([other]).sync_document(db_session, org, d2)
    builder = OutgoingBuilder(
        (T.REFERENCES,),
        rows={str(d1): [_rel(org, T.REFERENCES, d1, d3), _rel(org, T.REFERENCES, d3, d1)]},
    )
    service = GraphRelationService([builder])
    result = await service.sync_document(db_session, org, d1)
    assert (result.created, result.rejected, result.deleted) == (1, 1, 0)
    assert _edges(graph) == {(str(d2), str(d1)), (str(d1), str(d3))}
    # d1 stops citing d3: its outgoing edge goes, d2's edge into d1 stays.
    builder.rows[str(d1)] = []
    result = await service.sync_document(db_session, org, d1)
    assert result.deleted == 1
    assert _edges(graph) == {(str(d2), str(d1))}


async def test_a_plain_builder_still_owns_both_directions(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    org, (d1, d2, _d3) = await _seed(db_session)
    builder = Builder((T.SUPERSEDES,), rows={str(d1): [_rel(org, T.SUPERSEDES, d2, d1)]})
    service = GraphRelationService([builder])
    assert (await service.sync_document(db_session, org, d1)).created == 1
    builder.rows[str(d1)] = []
    assert (await service.sync_document(db_session, org, UUID(str(d1)))).deleted == 1
