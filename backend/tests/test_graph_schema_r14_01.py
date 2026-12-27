"""Graph schema migration 0005: document relationship graph (R14-01).

No Neo4j: a fake Community-edition driver keeps the created schema objects by name, rejects
NODE KEY constraints the way Community does, and treats ``IF NOT EXISTS`` as a no-op for a
name that already exists. The tests check the 0005 content and that the full migration list
is repeatable (a second run, and a replay of every statement after the migration records are
lost, change nothing and raise nothing).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest

import app.domains.graph.migration_runner as runner_module
from app.core.config import settings
from app.domains.graph.schema import (
    DOCUMENT_RELATIONSHIP_TYPES,
    MIGRATIONS,
    NODE_KEYS,
    NODE_LABELS,
    RELATIONSHIP_TYPES,
)

_NAME_RE = re.compile(
    r"^CREATE\s+(?:FULLTEXT\s+INDEX|INDEX|CONSTRAINT)\s+(\S+)\s+IF NOT EXISTS", re.I
)


def _migration(version: str) -> Any:
    return next(m for m in MIGRATIONS if m.version == version)


# ---------------------------------------------------------------------------
# 0005 content
# ---------------------------------------------------------------------------


def test_versions_are_ordered_and_0006_is_the_latest() -> None:
    versions = [m.version for m in MIGRATIONS]
    assert versions == sorted(versions)
    assert versions[-1] == "0006"
    assert len(set(versions)) == len(versions)


def test_0005_adds_key_indexes_for_new_labels() -> None:
    statements = "\n".join(_migration("0005").statements)
    for label, key in (
        ("Collection", "collection_id"),
        ("Folder", "folder_id"),
        ("Topic", "topic_id"),
    ):
        assert label in NODE_LABELS
        assert NODE_KEYS[label] == key
        assert f"FOR (n:{label}) ON (n.organization_id, n.{key})" in statements


def test_0005_adds_chunk_document_index() -> None:
    statements = "\n".join(_migration("0005").statements)
    assert "FOR (c:Chunk) ON (c.organization_id, c.source_document_id)" in statements


def test_relation_id_is_indexed_for_every_document_relationship_type() -> None:
    statements = [*_migration("0005").statements, *_migration("0006").statements]
    for rel_type in DOCUMENT_RELATIONSHIP_TYPES:
        expected = f"FOR ()-[r:{rel_type}]-() ON (r.relation_id)"
        assert any(expected in s for s in statements), rel_type


def test_0005_full_text_indexes() -> None:
    statements = "\n".join(_migration("0005").statements)
    assert "CREATE FULLTEXT INDEX entity_name_ft IF NOT EXISTS" in statements
    assert "FOR (n:Entity|EntityAlias) ON EACH [n.canonical_name, n.normalized_name]" in (
        statements
    )
    assert "CREATE FULLTEXT INDEX document_title_ft IF NOT EXISTS" in statements
    assert "FOR (d:Document) ON EACH [d.title]" in statements


def test_0005_is_community_compatible() -> None:
    for statement in _migration("0005").statements:
        assert "IF NOT EXISTS" in statement
        assert "CONSTRAINT" not in statement
        assert "NODE KEY" not in statement
        assert "VECTOR" not in statement.upper()  # vectors stay in Qdrant


def test_document_relationship_types_do_not_widen_the_entity_vocabulary() -> None:
    """The admin relation API and GraphRAG traversal keep the entity-to-entity types."""
    shared = set(DOCUMENT_RELATIONSHIP_TYPES) & set(RELATIONSHIP_TYPES)
    assert shared == {"SUPERSEDES"}
    assert "HAS_CHUNK" not in RELATIONSHIP_TYPES
    assert len(DOCUMENT_RELATIONSHIP_TYPES) == len(set(DOCUMENT_RELATIONSHIP_TYPES))


def test_schema_object_names_are_unique_across_migrations() -> None:
    """A name reused for a different schema would fail on a real server."""
    by_name: dict[str, str] = {}
    for migration in MIGRATIONS:
        for statement in migration.statements:
            match = _NAME_RE.match(statement.strip())
            assert match is not None, statement[:60]
            name = match.group(1)
            body = statement.strip().split("\n", 1)[1]
            assert by_name.setdefault(name, body) == body, name


# ---------------------------------------------------------------------------
# Repeatability on a Community-edition fake
# ---------------------------------------------------------------------------


@dataclass
class _Result:
    records: list[dict[str, Any]] = field(default_factory=list)

    async def data(self) -> list[dict[str, Any]]:
        return self.records

    async def consume(self) -> None:
        return None


@dataclass
class _CommunityGraph:
    schema: dict[str, str] = field(default_factory=dict)
    versions: set[str] = field(default_factory=set)
    ddl_runs: int = 0

    def session(self, **_: Any) -> _Session:
        return _Session(self)


class _Tx:
    def __init__(self, graph: _CommunityGraph) -> None:
        self.graph = graph

    async def run(self, _cypher: str, **params: Any) -> _Result:
        self.graph.versions.add(str(params["version"]))
        return _Result()


class _Session:
    def __init__(self, graph: _CommunityGraph) -> None:
        self.graph = graph

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def run(self, statement: str, **_: Any) -> _Result:
        if statement.lstrip().startswith("MATCH (m:__GraphMigration)"):
            return _Result([{"version": v} for v in sorted(self.graph.versions)])
        if "IS NODE KEY" in statement:
            raise RuntimeError("Node Key constraint requires Neo4j Enterprise Edition")
        match = _NAME_RE.match(statement)
        assert match is not None, statement[:60]
        self.graph.ddl_runs += 1
        self.graph.schema.setdefault(match.group(1), statement)
        return _Result()

    async def execute_write(self, work: Any) -> None:
        await work(_Tx(self.graph))


def _patched(graph: _CommunityGraph) -> Any:
    return (
        patch.object(settings, "enterprise_graph_enabled", True),
        patch.object(settings, "neo4j_database", "neo4j"),
        patch.object(settings, "neo4j_query_timeout_seconds", 5.0),
        patch("app.domains.graph.migration_runner.get_driver", return_value=graph),
    )


@pytest.mark.asyncio
async def test_migrations_apply_on_community_and_rerun_is_a_no_op() -> None:
    graph = _CommunityGraph()
    a, b, c, d = _patched(graph)
    with a, b, c, d:
        first = await runner_module.run_graph_migrations()
        schema_after_first = dict(graph.schema)
        runs_after_first = graph.ddl_runs
        second = await runner_module.run_graph_migrations()

    assert first.success and first.applied == [m.version for m in MIGRATIONS]
    assert second.success and second.applied == []
    assert second.already_applied == [m.version for m in MIGRATIONS]
    assert graph.ddl_runs == runs_after_first  # nothing re-executed
    assert graph.schema == schema_after_first
    for name in ("entity_name_ft", "document_title_ft", "chunk_org_source_document_idx"):
        assert name in graph.schema
    # 0001 node keys became composite indexes on Community.
    assert graph.schema["document_org_document_key"].startswith("CREATE INDEX")


@pytest.mark.asyncio
async def test_replaying_every_statement_after_lost_records_changes_nothing() -> None:
    graph = _CommunityGraph()
    a, b, c, d = _patched(graph)
    with a, b, c, d:
        await runner_module.run_graph_migrations()
        schema_after_first = dict(graph.schema)
        graph.versions.clear()  # migration records lost: every statement runs again
        replay = await runner_module.run_graph_migrations()

    assert replay.success
    assert replay.applied == [m.version for m in MIGRATIONS]
    assert graph.schema == schema_after_first
