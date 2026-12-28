"""Foreign keys inside the archive must resolve (R17-06).

Tables arrive in load order, so a parent is normally complete before its children; a value
whose parent is not complete yet (self references, deferred cycle columns) waits until the
parent table ends. Only counts are reported, never ids. A reference to a user outside the
archive is not an error: members are remapped and rows owned by a dropped member are
reassigned (R17-08), so it is only counted. References to the organization row are rewritten
to the new organization on import and are not checked. References to instance tables are
checked by the reference checks against the target.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Table

from app.domains.portability.registry import Policy, RuleKind, get_entry
from app.domains.portability.services.import_.schemas import Severity
from app.domains.portability.services.import_.sinks import Issues, RowSink

ORGANIZATIONS = "organizations"
USERS = "users"


@dataclass(frozen=True, slots=True)
class Edge:
    column: str
    parent: str
    parent_column: str
    to_user: bool


def build_edges(tables: Mapping[str, Table], names: set[str]) -> dict[str, list[Edge]]:
    edges: dict[str, list[Edge]] = {}
    for name in names:
        entry = get_entry(name)
        found = []
        for column in tables[name].columns:
            for fk in column.foreign_keys:
                parent = fk.column.table.name
                if parent == ORGANIZATIONS:
                    continue
                remap = entry.rule_for(column.name).kind is RuleKind.REMAP_USER
                found.append(Edge(column.name, parent, fk.column.name, remap or parent == USERS))
        if found:
            edges[name] = found
    return edges


class ForeignKeySink(RowSink):
    """``present`` are the tables that have a file in the archive."""

    def __init__(
        self,
        tables: Mapping[str, Table],
        present: set[str],
        issues: Issues,
        *,
        partial: bool,
    ) -> None:
        self._present = present
        self._issues = issues
        self._partial = partial
        self._edges = build_edges(tables, present)
        self._wanted: dict[str, set[str]] = defaultdict(set)
        for edge_list in self._edges.values():
            for edge in edge_list:
                if edge.parent in present:
                    self._wanted[edge.parent].add(edge.parent_column)
        self._values: dict[tuple[str, str], set[Any]] = defaultdict(set)
        self._done: set[str] = set()
        self._pending: dict[tuple[str, str], dict[tuple[str, str], set[Any]]] = defaultdict(
            lambda: defaultdict(set)
        )
        self._dangling: dict[tuple[str, str], int] = defaultdict(int)
        self._absent: dict[tuple[str, str], int] = defaultdict(int)
        self.unmapped_users = 0

    def rows(self, table: str, batch: list[dict[str, Any]]) -> None:
        for column in self._wanted.get(table, ()):
            self._values[(table, column)].update(r[column] for r in batch if column in r)
        for edge in self._edges.get(table, ()):
            for row in batch:
                value = row.get(edge.column)
                if value is not None:
                    self._check(table, edge, value)

    def _check(self, table: str, edge: Edge, value: Any) -> None:
        key = (edge.parent, edge.parent_column)
        if edge.parent not in self._present:
            self._miss(table, edge, 1, absent=True)
        elif edge.parent in self._done:
            if value not in self._values[key]:
                self._miss(table, edge, 1)
        else:
            self._pending[key][(table, edge.column)].add(value)

    def _miss(self, table: str, edge: Edge, count: int, *, absent: bool = False) -> None:
        if count <= 0:
            return
        if edge.to_user:
            self.unmapped_users += count
        elif absent and get_entry(edge.parent).policy is not Policy.EXPORT:
            return  # instance table: checked against the target by the reference checks
        elif absent:
            self._absent[(table, edge.column)] += count
        else:
            self._dangling[(table, edge.column)] += count

    def end_table(self, table: str) -> None:
        self._done.add(table)
        self._resolve(table)

    def _resolve(self, parent: str) -> None:
        for column in self._wanted.get(parent, ()):
            key = (parent, column)
            for (child, child_column), values in self._pending.pop(key, {}).items():
                edge = next(e for e in self._edges[child] if e.column == child_column)
                self._miss(child, edge, len(values - self._values[key]))

    def _report(self, severity: Severity, table: str, column: str, count: int) -> None:
        self._issues.add(
            severity,
            "dangling_reference",
            "Rows refer to rows that are not in the archive.",
            table=table,
            column=column,
            count=count,
        )

    def finish(self) -> None:
        # A row that points at a missing row of a present table is always an error: the
        # apply step never writes a row whose parent was not imported. Only a parent table
        # that is missing as a whole is tolerated in a filtered (partial) archive.
        for (table, column), count in sorted(self._dangling.items()):
            self._report("error", table, column, count)
        for (table, column), count in sorted(self._absent.items()):
            self._report("warning" if self._partial else "error", table, column, count)
        if self.unmapped_users:
            self._issues.add(
                "info",
                "unmapped_user_references",
                "Rows refer to users who are not members in the archive; they are reassigned.",
                count=self.unmapped_users,
            )
