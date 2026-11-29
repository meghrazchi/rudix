"""Coverage round 2: relation writes against a driver whose execute_write returns a coroutine."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.test_graph_repositories_cov2 import (
    ORG,
    _FakeGraph,
    _install,
    _org_params,
    _rel,
    _Tx,
)


class _SyncWriteGraph(_FakeGraph):
    """execute_write hands back the un-awaited transaction coroutine."""

    async def execute_write(self, fn: Callable[[Any], Awaitable[Any]]) -> Any:
        return fn(_Tx(self.calls, self.records))


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (
            lambda: _rel.create_relation(
                organization_id=ORG, from_entity_id="a", to_entity_id="b", rel_type="OWNS"
            ),
            None,
        ),
        (
            lambda: _rel.create_relation_with_evidence(
                organization_id=ORG,
                from_entity_id="a",
                to_entity_id="b",
                rel_type="OWNS",
                relation_id="r",
                evidence_text="e",
            ),
            None,
        ),
        (
            lambda: _rel.update_relation_status(
                organization_id=ORG, relation_id="r", status="verified"
            ),
            True,
        ),
        (lambda: _rel.delete_relation_by_id(organization_id=ORG, relation_id="r"), True),
    ],
    ids=["create", "create_with_evidence", "update_status", "delete_by_id"],
)
async def test_relation_writes_await_coroutine_results(
    call: Callable[[], Awaitable[Any]], expected: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph = _SyncWriteGraph(records=[{"cnt": 1}])
    _install(monkeypatch, graph, enabled=True)
    assert await call() == expected
    assert set(_org_params(graph.calls)) == {ORG}
