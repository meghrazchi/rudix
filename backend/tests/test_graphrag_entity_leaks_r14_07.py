"""GraphRAG entity reads never surface an unreadable document's entities (R14-07).

Leak regression on ``EntityFakeGraph``, which evaluates the repository's Cypher (its
readable-document predicates included) over a small graph: an entity supported only by an
unreadable document, an alias found only in an unreadable document, another organization's
entity, and evidence chunks from both readable and unreadable documents.
"""

from __future__ import annotations

import pytest
from graphrag_entity_fakes import EntityFakeGraph

from app.core.config import settings
from app.domains.graph.repositories import _base as base_module
from app.domains.graph.repositories.graphrag_repository import (
    CONTAINS_ENTITY_LOOKUP_CYPHER,
    FULLTEXT_ENTITY_LOOKUP_CYPHER,
    GraphRAGRepository,
)

ORG = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
PUBLIC, SECRET = "doc-public", "doc-secret"
rag = GraphRAGRepository()


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> EntityFakeGraph:
    fake = EntityFakeGraph()
    fake.add_entity(ORG, "acme", "Acme Corp")
    fake.add_evidence(ORG, "acme", PUBLIC)
    fake.add_entity(ORG, "night", "Project Nightingale")
    fake.add_evidence(ORG, "night", SECRET)
    fake.add_entity(ORG, "globex", "Globex")
    fake.add_evidence(ORG, "globex", PUBLIC)
    fake.add_evidence(ORG, "globex", SECRET)
    fake.add_alias(ORG, "globex", "Globex Inc", PUBLIC)
    fake.add_alias(ORG, "globex", "Codename Falcon", SECRET)
    fake.add_entity(ORG, "joined", "AcmeCorp")
    fake.add_evidence(ORG, "joined", PUBLIC)
    fake.add_entity(OTHER, "foreign", "Acme Holdings")
    fake.add_evidence(OTHER, "foreign", "doc-foreign")
    fake.relate(ORG, "acme", "night")
    fake.relate(ORG, "acme", "globex")
    fake.relate(ORG, "night", "joined")
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "graph_entity_lookup_mode", "fulltext")
    monkeypatch.setattr(base_module, "get_driver", lambda: fake)
    return fake


def _ids(rows: list[dict]) -> list[str]:
    return [row["entity_id"] for row in rows]


@pytest.mark.isolation
@pytest.mark.parametrize("mode", ["fulltext", "contains"])
async def test_seed_lookup_hides_entities_and_aliases_of_unreadable_documents(
    graph: EntityFakeGraph, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setattr(settings, "graph_entity_lookup_mode", mode)

    async def find(name: str, org_wide: bool = False) -> list[dict]:
        return await rag.find_entities_by_name(
            organization_id=ORG,
            name_query=name,
            allowed_document_ids=None if org_wide else [PUBLIC],
        )

    assert await find("Nightingale") == []
    assert await find("Codename") == []  # the alias only appears in the unreadable document
    globex = await find("Globex")
    assert _ids(globex) == ["globex"] and globex[0]["aliases"] == ["Globex Inc"]
    assert "foreign" not in _ids(await find("Acme"))

    # Organization-wide access sees everything in the organization, nothing outside it.
    assert _ids(await find("Nightingale", org_wide=True)) == ["night"]
    assert (await find("Globex", org_wide=True))[0]["aliases"] == ["Codename Falcon", "Globex Inc"]
    assert "foreign" not in _ids(await find("Acme", org_wide=True))


async def test_empty_fulltext_result_falls_back_to_contains(graph: EntityFakeGraph) -> None:
    # "mecorp" is a mid-word substring of "AcmeCorp": no whole-term prefix matches it.
    rows = await rag.find_entities_by_name(
        organization_id=ORG, name_query="mecorp", allowed_document_ids=[PUBLIC]
    )
    assert _ids(rows) == ["joined"]
    assert graph.queries == [FULLTEXT_ENTITY_LOOKUP_CYPHER, CONTAINS_ENTITY_LOOKUP_CYPHER]

    graph.queries.clear()
    assert _ids(await rag.find_entities_by_name(organization_id=ORG, name_query="Globex")) == [
        "globex"
    ]
    assert graph.queries == [FULLTEXT_ENTITY_LOOKUP_CYPHER]


@pytest.mark.isolation
async def test_traversal_never_returns_an_entity_of_an_unreadable_document(
    graph: EntityFakeGraph,
) -> None:
    readable = await rag.find_related_entities(
        organization_id=ORG, entity_ids=["acme"], depth=2, allowed_document_ids=[PUBLIC]
    )
    # "night" is only in the unreadable document; "joined" is reached through it but is
    # itself readable, which is allowed (the entity has readable evidence of its own).
    assert _ids(readable) == ["globex", "joined"]

    everything = await rag.find_related_entities(organization_id=ORG, entity_ids=["acme"])
    assert _ids(everything) == ["globex", "night", "joined"]


@pytest.mark.isolation
async def test_evidence_reads_only_the_given_documents(graph: EntityFakeGraph) -> None:
    async def evidence(document_ids: list[str] | None) -> set[str]:
        rows = await rag.get_evidence_for_entities(
            organization_id=ORG, entity_ids=["globex", "night"], document_ids=document_ids
        )
        return {row["source_document_id"] for row in rows}

    assert await evidence([PUBLIC]) == {PUBLIC}
    assert await evidence(None) == {PUBLIC, SECRET}
    graph.queries.clear()
    # An empty readable set reads nothing, and never reaches the graph.
    assert await evidence([]) == set()
    assert graph.queries == []
