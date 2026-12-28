"""Generic seeder: one minimal valid row per exported table, from the registry (R17-11)."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Column, Table, insert
from sqlalchemy import types as sat
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.domains.admin.services.feature_flag_service import _SETTINGS_ATTR
from app.domains.portability.registry import (
    Policy,
    RuleKind,
    exported_tables,
    fk_edges,
    get_entry,
    load_order,
    table_names,
)
from app.models.permissions import PermissionType

FIXED_TIME = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
SENTINEL = "SENTINEL-SECRET"
SECRET_KINDS = (RuleKind.DROP, RuleKind.REDACT, RuleKind.REISSUE)
# Tables whose rows the generic builder cannot invent (set in ``OVERRIDES``).
OVERRIDES: dict[str, dict[str, Any]] = {
    "organization_members": {"role": "owner"},
    "custom_role_permissions": {"permission": next(iter(PermissionType)).value},
    "org_feature_flag_overrides": {"flag_name": next(iter(_SETTINGS_ATTR))},
}


@dataclass
class Seeded:
    org: UUID
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    sentinels: dict[tuple[str, str], str] = field(default_factory=dict)
    storage: dict[str, bytes] = field(default_factory=dict)
    reference: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def first(self, table: str) -> dict[str, Any]:
        return self.rows[table][0]


def table_order() -> list[str]:
    order, _ = load_order(fk_edges(Base.metadata.tables.values()), tables=table_names())
    return order


def _enum_value(kind: Any) -> Any:
    if isinstance(kind, sat.Enum):
        if kind.enum_class is not None:
            first = next(iter(kind.enum_class))
            return first.value if isinstance(first, enum.Enum) else first
        return kind.enums[0]
    return None


_IN_CHECK = re.compile(r"(\w+)\s+IN\s*\(([^)]*)\)", re.IGNORECASE)


def check_choices(table: Table) -> dict[str, str]:
    """First allowed literal of every ``col IN ('a', 'b')`` check constraint."""
    out: dict[str, str] = {}
    for constraint in table.constraints:
        if isinstance(constraint, CheckConstraint):
            for column, body in _IN_CHECK.findall(str(constraint.sqltext)):
                first = body.split(",")[0].strip().strip("'\"")
                out.setdefault(column, first)
    return out


_LENGTH_CHECK = re.compile(r"length\((\w+)\)\s*=\s*(\d+)", re.IGNORECASE)


def check_lengths(table: Table) -> dict[str, int]:
    """Exact lengths required by ``length(col) = N`` check constraints."""
    out: dict[str, int] = {}
    for constraint in table.constraints:
        if isinstance(constraint, CheckConstraint):
            for column, size in _LENGTH_CHECK.findall(str(constraint.sqltext)):
                out[column] = int(size)
    return out


def _string(table: str, column: Column[Any], tag: str, counter: int) -> str:
    text = f"{tag}-{table}.{column.name}-{counter}"
    length = getattr(column.type, "length", None)
    if length is not None and len(text) > length:
        text = text[-length:]
    return text


def _value(table: str, column: Column[Any], tag: str, counter: int) -> Any:
    kind = column.type
    enum_value = _enum_value(kind)
    if enum_value is not None:
        return enum_value
    if isinstance(kind, sat.Uuid):
        return uuid4()
    if isinstance(kind, sat.Boolean):
        return False
    if isinstance(kind, sat.DateTime):
        return FIXED_TIME
    if isinstance(kind, sat.Date):
        return date(2026, 1, 2)
    if isinstance(kind, sat.Integer):  # includes BigInteger
        return counter
    if isinstance(kind, sat.Float):
        return 0.5
    if isinstance(kind, sat.Numeric):
        return Decimal("1.5")
    if isinstance(kind, sat.LargeBinary):
        return b"x"
    if isinstance(kind, sat.JSON | postgresql.JSONB):
        return {}
    if isinstance(kind, sat.String | sat.Text):
        return _string(table, column, tag, counter)
    raise TypeError(f"no generic value for {table}.{column.name}: {kind!r}")


def _sentinel_for(column: Column[Any], text: str) -> Any:
    kind = column.type
    if isinstance(kind, sat.JSON | postgresql.JSONB):
        return {"secret": text}
    if isinstance(kind, sat.String | sat.Text) and _enum_value(kind) is None:
        length = getattr(kind, "length", None)
        return text if length is None or length >= len(text) else None
    return None


def build_row(
    table: Table,
    seeded: Seeded,
    *,
    tag: str,
    counter: int,
    secrets: bool,
    context: dict[str, UUID],
) -> dict[str, Any]:
    entry = get_entry(table.name)
    values: dict[str, Any] = {}
    for column in table.columns:
        if column.computed is not None or isinstance(column.type, postgresql.TSVECTOR):
            continue
        rule = entry.rule_for(column.name).kind
        fks = list(column.foreign_keys)
        if column.name == "organization_id":
            values[column.name] = seeded.org
        elif column.primary_key and fks:
            values[column.name] = _fk_value(fks[0].column, seeded, table.name, column.name)
        elif fks:
            parent = fks[0].column
            needed = not column.nullable or any(h.fk_column == column.name for h in entry.parent)
            if needed:
                values[column.name] = _fk_value(parent, seeded, table.name, column.name)
        elif secrets and rule in SECRET_KINDS:
            text = f"{SENTINEL}:{tag}:{table.name}.{column.name}"
            sentinel = _sentinel_for(column, text)
            if sentinel is not None:
                values[column.name] = sentinel
                seeded.sentinels[(table.name, column.name)] = text
            elif not column.nullable and column.default is None and column.server_default is None:
                values[column.name] = _value(table.name, column, tag, counter)
        elif (
            not column.nullable
            and column.default is None
            and column.server_default is None
            and not column.primary_key
        ):
            values[column.name] = _value(table.name, column, tag, counter)
        elif column.primary_key and isinstance(column.type, sat.Uuid):
            values[column.name] = uuid4()
        elif column.primary_key and column.default is None:
            values[column.name] = _value(table.name, column, tag, counter)
    for name, size in check_lengths(table).items():
        if isinstance(values.get(name), str):
            values[name] = values[name][:size].ljust(size, "0")
    for name, choice in check_choices(table).items():
        if name in values and isinstance(values[name], str):
            values[name] = choice
    if table.name == "data_scope_assignments":  # exactly one of two optional targets
        target = next(iter(table.c.collection_id.foreign_keys)).column
        values["collection_id"] = _fk_value(target, seeded, table.name, "collection_id")
    values.update(OVERRIDES.get(table.name, {}))
    return values


def _fk_value(target: Column[Any], seeded: Seeded, table: str, column: str) -> Any:
    parent = target.table.name
    if parent == "organizations" and target.name == "id":
        return seeded.org
    rows = seeded.rows.get(parent)
    if not rows:
        raise LookupError(f"{table}.{column} needs a row of {parent}")
    return rows[0][target.name]


async def seed_organization(
    session: AsyncSession,
    org: UUID,
    *,
    tag: str,
    secrets: bool = False,
    skip: frozenset[str] = frozenset(),
    collect: dict[str, str] | None = None,
) -> Seeded:
    """Insert one row into every exported table for ``org`` (organizations row included)."""
    seeded = Seeded(org=org)
    tables = Base.metadata.tables
    exported = set(exported_tables())
    for counter, name in enumerate(table_order(), start=1):
        policy = get_entry(name).policy
        if name in skip or (name not in exported and policy is not Policy.REFERENCE_ONLY):
            continue
        try:
            values = build_row(
                tables[name], seeded, tag=tag, counter=counter, secrets=secrets, context={}
            )
        except LookupError as error:
            if collect is None:
                raise
            collect[name] = str(error)
            continue
        if name == "organizations":
            values.update(id=org, slug=f"org-{tag}-{org.hex[:8]}", name=f"Org {tag}")
        try:
            async with session.begin_nested():
                await session.execute(insert(tables[name]).values(**values))
        except Exception as error:
            if collect is None:
                raise
            collect[name] = str(error).split("[SQL")[0][:200]
            continue
        seeded.rows.setdefault(name, []).append(values)
        if policy is Policy.REFERENCE_ONLY:
            seeded.reference.setdefault(name, []).append(values)
    await session.commit()
    return seeded


async def copy_reference(session: AsyncSession, seeded: Seeded) -> None:
    """Insert the instance (reference-only) rows of ``seeded`` into another database."""
    tables = Base.metadata.tables
    for name, rows in seeded.reference.items():
        for values in rows:
            await session.execute(insert(tables[name]).values(**values))
    await session.commit()
