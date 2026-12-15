"""Portability registry: how every ORM table travels in an organization archive."""

from app.domains.portability.registry.catalog import (
    NON_SECRET_COLUMNS,
    SECRET_COLUMN_PATTERN,
    exported_tables,
    get_entry,
    iter_entries,
    load_order,
    looks_secret,
    table_names,
)
from app.domains.portability.registry.model import (
    ColumnRule,
    JsonRef,
    ParentHop,
    Policy,
    RuleKind,
    Scope,
    TableEntry,
)

__all__ = [
    "NON_SECRET_COLUMNS",
    "SECRET_COLUMN_PATTERN",
    "ColumnRule",
    "JsonRef",
    "ParentHop",
    "Policy",
    "RuleKind",
    "Scope",
    "TableEntry",
    "exported_tables",
    "get_entry",
    "iter_entries",
    "load_order",
    "looks_secret",
    "table_names",
]
