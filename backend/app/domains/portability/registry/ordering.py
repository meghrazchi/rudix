"""Load order of exported tables with column-level deferred foreign keys (R17-01)."""

from __future__ import annotations

import heapq
from collections.abc import Iterable, Mapping
from typing import NamedTuple

from sqlalchemy import Table

from app.domains.portability.registry.catalog import exported_tables


class FkEdge(NamedTuple):
    """A foreign key: ``column`` of the child table points at ``parent``."""

    column: str
    parent: str
    nullable: bool


def fk_edges(tables: Iterable[Table]) -> dict[str, list[FkEdge]]:
    """Foreign-key edges of SQLAlchemy tables, keyed by child table name."""
    result: dict[str, list[FkEdge]] = {}
    for table in tables:
        result[table.name] = [
            FkEdge(column.name, fk.column.table.name, bool(column.nullable))
            for column in table.columns
            for fk in column.foreign_keys
        ]
    return result


def _reaches(deps: Mapping[str, set[str]], start: str, goal: str) -> bool:
    seen: set[str] = set()
    todo = [start]
    while todo:
        node = todo.pop()
        if node == goal:
            return True
        if node not in seen:
            seen.add(node)
            todo.extend(deps.get(node, ()))
    return False


def load_order(
    edges: Mapping[str, Iterable[FkEdge]],
    tables: Iterable[str] | None = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Order tables so parents load before children.

    ``edges`` maps a table to its foreign keys. Only ``tables`` (default: the exported
    tables) take part. Returns ``(order, deferred)``. ``deferred`` lists
    ``(table, fk_column)`` pairs: every NULLABLE foreign key that lies on a cycle (a self
    reference included). The importer inserts those columns as NULL and sets them in a
    second pass. NOT NULL foreign keys are never deferred; if they alone form a cycle the
    graph cannot be loaded and ``ValueError`` is raised. Output is deterministic.
    """
    nodes = sorted(set(exported_tables() if tables is None else tables))
    members = set(nodes)
    fks = {n: sorted({e for e in edges.get(n, ()) if e.parent in members}) for n in nodes}
    all_deps = {n: {e.parent for e in fks[n]} for n in nodes}
    deferred: list[tuple[str, str]] = []
    hard: dict[str, set[str]] = {n: set() for n in nodes}
    for node in nodes:
        for edge in fks[node]:
            on_cycle = edge.parent == node or _reaches(all_deps, edge.parent, node)
            if edge.nullable and on_cycle:
                deferred.append((node, edge.column))
            else:
                hard[node].add(edge.parent)
    order = _kahn(nodes, hard)
    return order, sorted(deferred)


def _kahn(nodes: list[str], deps: Mapping[str, set[str]]) -> list[str]:
    waiting = {n: len(deps[n]) for n in nodes}
    children: dict[str, list[str]] = {n: [] for n in nodes}
    for node in nodes:
        for parent in deps[node]:
            children[parent].append(node)
    ready = [n for n in nodes if waiting[n] == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        node = heapq.heappop(ready)
        order.append(node)
        for child in children[node]:
            waiting[child] -= 1
            if waiting[child] == 0:
                heapq.heappush(ready, child)
    if len(order) != len(nodes):
        stuck = sorted(set(nodes) - set(order))
        raise ValueError(f"NOT NULL foreign keys form a cycle: {stuck}")
    return order
