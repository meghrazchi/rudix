"""Portability registry: how every ORM table travels in an organization archive."""

from app.domains.portability.registry.catalog import (
    exported_tables,
    get_entry,
    iter_entries,
    table_names,
)
from app.domains.portability.registry.model import (
    ColumnRule,
    JsonRef,
    MembershipVia,
    ParentHop,
    Policy,
    RuleKind,
    Scope,
    TableEntry,
)
from app.domains.portability.registry.ordering import FkEdge, fk_edges, load_order
from app.domains.portability.registry.reviewed_json import REVIEWED_JSON_COLUMNS
from app.domains.portability.registry.secret_gate import (
    NON_SECRET_COLUMNS,
    SECRET_COLUMN_PATTERN,
    looks_secret,
)

__all__ = [
    "NON_SECRET_COLUMNS",
    "REVIEWED_JSON_COLUMNS",
    "SECRET_COLUMN_PATTERN",
    "ColumnRule",
    "FkEdge",
    "JsonRef",
    "MembershipVia",
    "ParentHop",
    "Policy",
    "RuleKind",
    "Scope",
    "TableEntry",
    "exported_tables",
    "fk_edges",
    "get_entry",
    "iter_entries",
    "load_order",
    "looks_secret",
    "table_names",
]
