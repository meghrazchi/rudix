"""Coverage round 2 for the graph seed utility and migration runner edge cases."""

from __future__ import annotations

import runpy
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import settings
from app.domains.graph import migration_runner as mr
from app.domains.graph import seed
from app.domains.graph.schema import GraphMigration

NODE_KEY = (
    "CREATE CONSTRAINT doc_key IF NOT EXISTS FOR (n:Document) "
    "REQUIRE (n.organization_id, n.document_id) IS NODE KEY"
)


class _Result:
    def __init__(self, records: list[dict[str, Any]] | None = None) -> None:
        self.records = records or []
        self.consumed = False

    async def consume(self) -> None:
        self.consumed = True

    async def data(self) -> list[dict[str, Any]]:
        return self.records


class _Session:
    def __init__(self, driver: _Driver) -> None:
        self.driver = driver

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def run(self, statement: str, **params: Any) -> _Result:
        self.driver.statements.append(statement)
        self.driver.params.append(params)
        return await self.driver.on_run(statement)

    async def execute_write(self, fn: Any) -> None:
        await fn(SimpleNamespace(run=self.run))


class _Driver:
    def __init__(self, on_run: Any = None) -> None:
        self.statements: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.databases: list[str] = []
        self._on_run = on_run

    async def on_run(self, statement: str) -> _Result:
        if self._on_run is not None:
            return await self._on_run(statement)
        return _Result()

    def session(self, *, database: str) -> _Session:
        self.databases.append(database)
        return _Session(self)


# ---- seed -----------------------------------------------------------------------------------


async def test_seed_graph_skips_when_graph_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)

    async def _must_not_init() -> None:
        raise AssertionError("neo4j must not be initialised when the graph is disabled")

    monkeypatch.setattr("app.clients.neo4j_client.init_neo4j", _must_not_init)
    assert await seed.seed_graph() is None


async def test_seed_graph_stops_without_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    inits: list[bool] = []

    async def _init() -> None:
        inits.append(True)

    monkeypatch.setattr("app.clients.neo4j_client.init_neo4j", _init)
    monkeypatch.setattr("app.clients.neo4j_client.get_driver", lambda: None)
    await seed.seed_graph()
    assert inits == [True]


async def test_seed_graph_runs_every_statement_with_seed_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    driver = _Driver()

    async def _init() -> None:
        return None

    monkeypatch.setattr("app.clients.neo4j_client.init_neo4j", _init)
    monkeypatch.setattr("app.clients.neo4j_client.get_driver", lambda: driver)
    await seed.seed_graph()
    expected = [s.strip() for s in seed._SEED_CYPHER.strip().split(";") if s.strip()]
    assert driver.statements == expected
    assert driver.databases == [settings.neo4j_database]
    assert all(
        p["org_id"] == "seed-org-1" and p["workspace_id"] == "seed-ws-1" for p in driver.params
    )
    assert "DETACH DELETE" in driver.statements[0]


def test_seed_module_main_guard_is_a_noop_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    namespace = runpy.run_module("app.domains.graph.seed", run_name="__main__")
    assert namespace["_ORG_ID"] == "seed-org-1"


# ---- migration runner -----------------------------------------------------------------------


def test_node_key_conversion_only_for_node_key_constraints() -> None:
    converted = mr._node_key_to_composite_index(NODE_KEY)
    assert converted == (
        "CREATE INDEX doc_key IF NOT EXISTS\nFOR (n:Document) ON (n.organization_id, n.document_id)"
    )
    assert (
        mr._node_key_to_composite_index("CREATE INDEX x IF NOT EXISTS FOR (n:A) ON (n.b)") is None
    )


async def test_get_migration_status_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert await mr.get_migration_status() == []

    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(mr, "get_driver", lambda: None)
    assert await mr.get_migration_status() == []

    async def _fail(statement: str) -> _Result:
        raise RuntimeError("neo4j down")

    monkeypatch.setattr(mr, "get_driver", lambda: _Driver(_fail))
    assert await mr.get_migration_status() == []

    async def _records(statement: str) -> _Result:
        return _Result([{"version": "v1", "description": "d", "applied_at": "t"}, {}])

    monkeypatch.setattr(mr, "get_driver", lambda: _Driver(_records))
    assert await mr.get_migration_status() == [
        {"version": "v1", "description": "d", "applied_at": "t"},
        {"version": "", "description": "", "applied_at": ""},
    ]


async def test_apply_migration_falls_back_to_composite_index_on_community_edition() -> None:
    async def _community(statement: str) -> _Result:
        if "NODE KEY" in statement:
            raise RuntimeError("Enterprise Edition required for NODE KEY constraints")
        return _Result()

    driver = _Driver(_community)
    migration = GraphMigration(version="v-test", description="d", statements=[NODE_KEY])
    await mr._apply_migration(driver, "neo4j", migration, 5.0)
    assert driver.statements[0] == NODE_KEY
    assert driver.statements[1].startswith("CREATE INDEX doc_key IF NOT EXISTS")
    assert "MERGE (m:__GraphMigration" in driver.statements[2]
    assert driver.params[2]["version"] == "v-test"


async def test_apply_migration_reraises_unrecoverable_errors() -> None:
    async def _broken(statement: str) -> _Result:
        raise RuntimeError("syntax error")

    migration = GraphMigration(version="v-test", description="d", statements=["BAD CYPHER"])
    with pytest.raises(RuntimeError, match="syntax error"):
        await mr._apply_migration(_Driver(_broken), "neo4j", migration, 5.0)

    migration = GraphMigration(version="v-test", description="d", statements=[NODE_KEY])
    with pytest.raises(RuntimeError, match="syntax error"):
        await mr._apply_migration(_Driver(_broken), "neo4j", migration, 5.0)
