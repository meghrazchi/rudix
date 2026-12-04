"""Graph write-path fixes (R14-01).

1. Write order: evidence links (which MERGE the Chunk node) land before aliases (which
   ``OPTIONAL MATCH`` the chunk to write ``MENTIONS``), so a document's first run keeps its
   ``MENTIONS`` edges. Checked on a fake driver that applies the real batch Cypher's node
   semantics (no Neo4j).
2. Provenance: ``workspace_id``, ``source_connector`` and ``document_version_id`` are filled
   on entity, alias, evidence and relation rows; the connector key is read org-scoped.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.domains.graph.repositories import entity_batch, fact_batch
from app.domains.graph.repositories.batch_writes import (
    AliasWriteRow,
    EntityWriteRow,
    EvidenceWriteRow,
)
from app.domains.graph.services.entity_resolution_service import EntityResolutionService
from app.domains.graph.services.graph_service import GraphService
from app.models.connector import ConnectorConnection, ConnectorProvider, ExternalItem
from app.models.enums import ConnectorAuthType, ExternalItemType
from app.models.organization import Organization
from app.workers.ingestion import graph_rows
from app.workers.ingestion.graph_rows import (
    DocumentProvenance,
    EntityWrites,
    collect_entity_writes,
    document_provenance,
    relation_rows,
    write_entity_rows,
)

# ---------------------------------------------------------------------------
# Fake graph with the batch Cypher's node semantics
# ---------------------------------------------------------------------------


@dataclass
class _Graph:
    entities: set[tuple[str, str]] = field(default_factory=set)
    chunks: set[tuple[str, str]] = field(default_factory=set)
    aliases: set[tuple[str, str]] = field(default_factory=set)
    mentions: set[tuple[str, str, str]] = field(default_factory=set)

    def session(self, **_: Any) -> _Session:
        return _Session(self)

    def apply(self, cypher: str, rows: list[dict[str, Any]], org: str) -> None:
        for row in rows:
            if cypher == entity_batch.UPSERT_ENTITIES_CYPHER:
                self.entities.add((org, row["entity_id"]))
            elif cypher == fact_batch.LINK_EVIDENCE_CYPHER:
                self.chunks.add((org, row["chunk_id"]))  # MERGE (c:Chunk ...)
                self.entities.add((org, row["entity_id"]))
            elif cypher == entity_batch.UPSERT_ALIASES_CYPHER:
                if (org, row["entity_id"]) not in self.entities:
                    continue  # MATCH (e:Entity ...) finds nothing
                self.aliases.add((org, row["alias_id"]))
                if (org, row["chunk_id"]) in self.chunks:  # OPTIONAL MATCH (c:Chunk ...)
                    self.mentions.add((org, row["chunk_id"], row["alias_id"]))
            else:  # pragma: no cover - only the three batch statements run here
                raise AssertionError(cypher[:60])


class _Tx:
    def __init__(self, graph: _Graph) -> None:
        self.graph = graph

    async def run(self, cypher: str, **params: Any) -> None:
        self.graph.apply(cypher, params["rows"], params["organization_id"])


class _Session:
    def __init__(self, graph: _Graph) -> None:
        self.graph = graph

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def execute_write(self, work: Any) -> None:
        await work(_Tx(self.graph))


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> _Graph:
    fake = _Graph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


def _writes(chunk_ids: list[UUID], document_id: UUID) -> EntityWrites:
    writes = EntityWrites()
    for index, chunk_id in enumerate(chunk_ids):
        entity_id = f"entity-{index}"
        writes.entities.append(
            EntityWriteRow(
                entity_id=entity_id,
                entity_type="policy",
                canonical_name=f"Policy {index}",
                normalized_name=f"policy {index}",
            )
        )
        writes.evidence.append(
            EvidenceWriteRow(
                entity_id=entity_id,
                chunk_id=chunk_id,
                source_document_id=document_id,
                citation_reference=f"doc, chunk {index}",
            )
        )
        writes.aliases.append(
            AliasWriteRow(
                entity_id=entity_id,
                alias_id=f"alias-{index}",
                alias_name=f"Policy {index}",
                normalized_name=f"policy {index}",
                source_document_id=document_id,
                chunk_id=chunk_id,
            )
        )
    return writes


async def test_first_run_writes_mentions_edges(graph: _Graph) -> None:
    org, document_id = uuid4(), uuid4()
    chunk_ids = [uuid4(), uuid4(), uuid4()]
    deps = SimpleNamespace(graph_service=GraphService())

    await write_entity_rows(deps, org, _writes(chunk_ids, document_id))

    assert len(graph.aliases) == 3
    assert graph.mentions == {
        (str(org), str(chunk_id), f"alias-{index}") for index, chunk_id in enumerate(chunk_ids)
    }


async def test_aliases_before_evidence_would_drop_mentions(graph: _Graph) -> None:
    """The pre-R14-01 order on an empty graph: the regression the new order fixes."""
    org = uuid4()
    writes = _writes([uuid4(), uuid4()], uuid4())
    service = GraphService()
    await service.upsert_entities_batch(organization_id=org, rows=writes.entities)
    await service.upsert_entity_aliases_batch(organization_id=org, rows=writes.aliases)
    await service.link_evidence_batch(organization_id=org, rows=writes.evidence)
    assert graph.mentions == set()


async def test_mentions_stay_inside_the_organisation(graph: _Graph) -> None:
    """A chunk written for organisation A never satisfies organisation B's alias."""
    org_a, org_b, chunk_id = uuid4(), uuid4(), uuid4()
    service = GraphService()
    await write_entity_rows(
        SimpleNamespace(graph_service=service), org_a, _writes([chunk_id], uuid4())
    )
    only_alias = _writes([chunk_id], uuid4())
    await service.upsert_entities_batch(organization_id=org_b, rows=only_alias.entities)
    await service.upsert_entity_aliases_batch(organization_id=org_b, rows=only_alias.aliases)

    assert {m[0] for m in graph.mentions} == {str(org_a)}
    assert (str(org_b), "alias-0") in graph.aliases


# ---------------------------------------------------------------------------
# Provenance on the rows
# ---------------------------------------------------------------------------


_PROVENANCE = DocumentProvenance(
    workspace_id="org-1", source_connector="jira", document_version_id="version-1"
)


def _document(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": uuid4(),
        "organization_id": uuid4(),
        "filename": "policy.pdf",
        "ingestion_source": "upload",
        "connector_external_item_id": None,
        "current_version_id": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _entity(chunk_index: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        entity_id=uuid4(),
        type="policy",
        name="Alpha",
        original_name="Alpha",
        aliases=["Alpha Policy"],
        language="en",
        confidence=0.9,
        evidence_span="Alpha applies.",
        source_chunk_index=chunk_index,
    )


async def test_collect_entity_writes_fills_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_entity_resolution", False)
    deps = SimpleNamespace(entity_resolution_service=EntityResolutionService())
    document, chunk_id = _document(), uuid4()

    writes = await collect_entity_writes(
        deps,
        document,
        [_entity(0), _entity(1)],
        chunk_id_by_index={0: chunk_id, 1: None},
        page_by_index={0: 3},
        extraction_run_id=uuid4(),
        provenance=_PROVENANCE,
    )

    assert {row.workspace_id for row in writes.entities} == {"org-1"}
    for alias in writes.aliases:
        assert (alias.workspace_id, alias.source_connector) == ("org-1", "jira")
    assert len(writes.evidence) == 1  # no evidence without a chunk
    evidence = writes.evidence[0].params()
    assert evidence["workspace_id"] == "org-1"
    assert evidence["source_connector"] == "jira"
    assert evidence["document_version_id"] == "version-1"
    assert evidence["page_number"] == 3


async def test_alias_ids_do_not_depend_on_the_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    """Filling source_connector must not change alias ids already in the graph."""
    monkeypatch.setattr(settings, "feature_enable_entity_resolution", False)
    deps = SimpleNamespace(entity_resolution_service=EntityResolutionService())
    document, entity, chunk_id = _document(), _entity(0), uuid4()
    ids = []
    for provenance in (_PROVENANCE, DocumentProvenance(workspace_id="org-1")):
        writes = await collect_entity_writes(
            deps,
            document,
            [entity],
            chunk_id_by_index={0: chunk_id},
            page_by_index={},
            extraction_run_id=uuid4(),
            provenance=provenance,
        )
        ids.append(writes.aliases[0].alias_id)
    assert ids[0] == ids[1]


def test_relation_rows_fill_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "relation_extraction_review_mode", True)
    relation = SimpleNamespace(
        from_entity_id=uuid4(),
        to_entity_id=uuid4(),
        rel_type="RELATES_TO",
        relation_id=uuid4(),
        evidence_span="Alpha relates to Beta.",
        source_chunk_index=0,
        confidence=0.8,
    )
    rows = relation_rows(
        SimpleNamespace(),
        _document(),
        [relation],
        chunk_id_by_index={0: uuid4()},
        page_by_index={0: 1},
        extraction_run_id=uuid4(),
        provenance=_PROVENANCE,
    )
    params = rows[0].params()
    assert (params["workspace_id"], params["source_connector"]) == ("org-1", "jira")
    assert params["status"] == "unverified"


# ---------------------------------------------------------------------------
# document_provenance
# ---------------------------------------------------------------------------


def _session_local(session: AsyncSession) -> Any:
    @asynccontextmanager
    async def _factory() -> AsyncIterator[AsyncSession]:
        yield session

    return _factory


def _no_session() -> Any:
    def _factory() -> Any:
        raise AssertionError("no database read expected")

    return _factory


async def test_upload_document_provenance_reads_nothing() -> None:
    version_id = uuid4()
    document = _document(current_version_id=version_id)
    provenance = await document_provenance(SimpleNamespace(SessionLocal=_no_session()), document)
    assert provenance == DocumentProvenance(
        workspace_id=str(document.organization_id),
        source_connector=None,
        document_version_id=str(version_id),
    )


async def test_connector_document_without_item_has_no_connector() -> None:
    document = _document(ingestion_source="connector")
    provenance = await document_provenance(SimpleNamespace(SessionLocal=_no_session()), document)
    assert provenance.source_connector is None
    assert provenance.document_version_id is None


async def test_document_without_provenance_attributes() -> None:
    """Fakes and older callers may pass objects without the optional columns."""
    document = SimpleNamespace(id=uuid4(), organization_id=uuid4())
    provenance = await document_provenance(SimpleNamespace(SessionLocal=_no_session()), document)
    assert provenance == DocumentProvenance(workspace_id=str(document.organization_id))


async def _connector_item(db_session: AsyncSession, key: str) -> ExternalItem:
    org = Organization(name=f"Org {uuid4()}", slug=f"org-{uuid4().hex[:8]}")
    provider = ConnectorProvider(
        key=key,
        display_name=key.title(),
        auth_type=ConnectorAuthType.oauth2.value,
        capabilities_json=[],
        config_schema_json={},
        rate_limits_json=[],
        export_formats_json=[],
        is_enabled=True,
    )
    db_session.add_all([org, provider])
    await db_session.flush()
    connection = ConnectorConnection(
        organization_id=org.id,
        provider_id=provider.id,
        display_name="Connection",
        auth_config_json={},
    )
    db_session.add(connection)
    await db_session.flush()
    item = ExternalItem(
        organization_id=org.id,
        connection_id=connection.id,
        provider_item_id=f"{key}-1",
        item_type=ExternalItemType.cloud_file.value,
        title="Item",
        source_url=f"https://{key}.example.test/items/1",
        content_hash="a" * 64,
        source_updated_at=datetime.now(UTC),
        metadata_json={},
        permissions_json={},
    )
    db_session.add(item)
    await db_session.flush()
    return item


async def test_connector_document_gets_provider_key(db_session: AsyncSession) -> None:
    item = await _connector_item(db_session, "r1401drive")
    document = _document(
        organization_id=item.organization_id,
        ingestion_source="connector",
        connector_external_item_id=item.id,
    )
    deps = SimpleNamespace(SessionLocal=_session_local(db_session))
    provenance = await document_provenance(deps, document)
    assert provenance.source_connector == "r1401drive"
    assert provenance.workspace_id == str(item.organization_id)


@pytest.mark.isolation
async def test_connector_lookup_is_organisation_scoped(db_session: AsyncSession) -> None:
    """A document of another organisation pointing at this item learns nothing."""
    item = await _connector_item(db_session, "r1401jira")
    document = _document(
        organization_id=uuid4(),
        ingestion_source="connector",
        connector_external_item_id=item.id,
    )
    deps = SimpleNamespace(SessionLocal=_session_local(db_session))
    provenance = await document_provenance(deps, document)
    assert provenance.source_connector is None


async def test_connector_lookup_failure_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    warnings: list[tuple[str, dict[str, Any]]] = []

    def _warning(event: str, **kwargs: Any) -> None:
        warnings.append((event, kwargs))

    monkeypatch.setattr(graph_rows.logger, "warning", _warning)

    def _broken() -> Any:
        raise RuntimeError("password=secret connection refused")

    document = _document(ingestion_source="connector", connector_external_item_id=uuid4())
    provenance = await document_provenance(SimpleNamespace(SessionLocal=_broken), document)

    assert provenance.source_connector is None
    assert warnings == [
        (
            "graph.provenance.connector_lookup_failed",
            {
                "document_id": str(document.id),
                "organization_id": str(document.organization_id),
                "error": "RuntimeError",
            },
        )
    ]
