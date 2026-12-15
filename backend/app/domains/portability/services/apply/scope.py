"""Which rows belong to one organization (R17-07): counts for verification, rollback deletes.

A tenant table is selected by its ``organization_id``; a tenant child (no usable column) by its
registry join path to an organization-scoped parent, never by a list of ids.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Table, false, select
from sqlalchemy.sql.elements import ColumnElement

from app.domains.portability.registry import Scope, get_entry


def scope_clause(
    table: Table, organization_id: UUID, tables: Mapping[str, Table]
) -> ColumnElement[bool] | None:
    """A ``WHERE`` clause for the organization's rows of ``table``, or None when unknown."""
    entry = get_entry(table.name)
    if entry.scope is Scope.TENANT_CHILD and entry.parent:
        hop = entry.parent[0]
        parent = tables[hop.parent_table]
        inner = scope_clause(parent, organization_id, tables)
        if inner is None:
            return None
        keys = list(parent.primary_key.columns)
        return table.columns[hop.fk_column].in_(select(keys[0]).where(inner))
    if "organization_id" in table.columns:
        column: Any = table.columns["organization_id"]
        return column == organization_id  # type: ignore[no-any-return]
    return None


def scope_filter(
    table: Table, organization_id: UUID, tables: Mapping[str, Table]
) -> ColumnElement[bool]:
    """``scope_clause`` for a table that must be scoped; an unscoped table matches nothing."""
    clause = scope_clause(table, organization_id, tables)
    return false() if clause is None else clause
